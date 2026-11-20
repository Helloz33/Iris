"""Live weather from Open-Meteo (free, no API key): "what's the temperature in Baden PA right now?"

A web search is the wrong tool for this: it returns web pages about a place, not the current
reading. This asks a weather service for the numbers and answers in one sentence.
Units follow the place: Fahrenheit and mph in the United States, Celsius and km/h elsewhere.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

import Config

GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"
TIMEOUT = 8

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
    "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}
_STATE_NAMES = {name.lower(): name for name in US_STATES.values()}

# World Meteorological Organization weather codes -> plain words
_SKY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "foggy", 48: "foggy",
        51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
        61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
        71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers",
        82: "heavy showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorms",
        96: "thunderstorms with hail", 99: "thunderstorms with hail"}


def _get(url: str, params: dict) -> dict:
    full = url + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(full, headers={"User-Agent": f"{Config.NAME}-assistant"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def split_place(place: str) -> tuple[str, str]:
    """'Baden PA' / 'Baden, Pennsylvania' -> ('Baden', 'Pennsylvania'). ('Tokyo', '') when there is no state."""
    text = " ".join(str(place).replace(",", " , ").split()).strip(" ,.?!")
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if len(parts) >= 2:
        region = parts[1]
        return parts[0], US_STATES.get(region.upper(), _STATE_NAMES.get(region.lower(), region))
    words = text.split()
    if len(words) >= 2 and words[-1].upper() in US_STATES and (words[-1].isupper() or len(words[-1]) == 2):
        return " ".join(words[:-1]), US_STATES[words[-1].upper()]
    for n in (3, 2, 1):                                      # "Baden Pennsylvania", "Fargo North Dakota"
        if len(words) > n and " ".join(words[-n:]).lower() in _STATE_NAMES:
            return " ".join(words[:-n]), _STATE_NAMES[" ".join(words[-n:]).lower()]
    return text, ""


def find_place(place: str) -> dict | None:
    """The best match for a place name: {'name', 'region', 'country_code', 'latitude', 'longitude'}."""
    name, region = split_place(place)
    if not name:
        return None
    results = _get(GEOCODE, {"name": name, "count": 10, "language": "en", "format": "json"}).get("results") or []
    if region:
        want = region.lower()
        matches = [r for r in results if want in (str(r.get("admin1", "")).lower(), str(r.get("country", "")).lower(),
                                                  str(r.get("country_code", "")).lower())]
        if not matches:
            return None
        results = matches
    if not results:
        return None
    best = results[0]
    return {"name": best.get("name", name), "region": best.get("admin1") or best.get("country") or "",
            "country_code": str(best.get("country_code", "")).upper(),
            "latitude": best["latitude"], "longitude": best["longitude"]}


def _plain_reason(exc: Exception) -> str:
    text = f"{type(exc).__name__} {exc}".lower()
    if "timed out" in text or "timeout" in text:
        return "the weather service took too long to answer"
    if any(w in text for w in ("urlopen", "resolve", "connect", "network", "unreachable", "ssl")):
        return "the weather service could not be reached (is the internet on?)"
    return "the weather service returned an error"


def get_weather(place: str = "", when: str = "now") -> str:
    """The weather now, today or tomorrow in one sentence. An empty place means Config.HOME_PLACE."""
    place = " ".join(str(place or "").split()) or Config.HOME_PLACE
    if not place:
        return ("Error: no place was given and no home place is set. Ask the user which town, and tell them "
                "they can set HOME_PLACE in Config.py so they do not have to say it.")
    when = str(when or "now").lower()
    try:
        spot = find_place(place)
        if not spot:
            return f"Error: the weather service does not know a place called {place}. Ask for the town and state or country."
        us = spot["country_code"] == "US"
        data = _get(FORECAST, {
            "latitude": spot["latitude"], "longitude": spot["longitude"],
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "temperature_unit": "fahrenheit" if us else "celsius",
            "wind_speed_unit": "mph" if us else "kmh", "timezone": "auto", "forecast_days": 3})
    except Exception as exc:
        return f"Error: {_plain_reason(exc)}. Tell the user plainly and do not try a web search for the weather instead."

    deg = "°F" if us else "°C"
    where = spot["name"] + (f", {spot['region']}" if spot["region"] and spot["region"] != spot["name"] else "")
    daily, now = data.get("daily") or {}, data.get("current") or {}

    def day(i: int) -> str:
        try:
            high, low = round(daily["temperature_2m_max"][i]), round(daily["temperature_2m_min"][i])
        except (KeyError, IndexError, TypeError):
            return ""
        sky = _SKY.get((daily.get("weather_code") or [None] * 3)[i], "")
        rain = (daily.get("precipitation_probability_max") or [None] * 3)[i]
        text = f"a high of {high}{deg} and a low of {low}{deg}"
        if sky:
            text = f"{sky}, with {text}"
        if isinstance(rain, (int, float)) and rain >= 20:
            text += f", {round(rain)}% chance of rain or snow"
        return text

    if "tomorrow" in when:
        tomorrow = day(1)
        return f"Tomorrow in {where}: {tomorrow}." if tomorrow else "Error: the forecast for tomorrow is not available."
    if "temperature_2m" not in now:
        return "Error: the weather service did not return a current reading."
    temp, feels = round(now["temperature_2m"]), round(now.get("apparent_temperature", now["temperature_2m"]))
    sky = _SKY.get(now.get("weather_code"), "")
    text = f"It is {temp}{deg}" + (f" and {sky}" if sky else "") + f" in {where} right now"
    if abs(feels - temp) >= 4:
        text += f" (feels like {feels}{deg})"
    today = day(0)
    return text + (f". Today: {today}." if today else ".")


# --- understanding plain requests (no model needed) ------------------------------------------
_ASK = re.compile(r"\b(weather|temperature|forecast|how (?:hot|cold|warm) is it|is it (?:going to |gonna )?(?:rain|snow)\w*|"
                  r"will it (?:rain|snow)|do i need (?:a |an |my )?(?:umbrella|jacket|coat))\b", re.I)
_PLACE = re.compile(r"\b(?:in|for|at|near)\s+(?!the\s+(?:morning|afternoon|evening)\b)(.+?)"
                    r"(?:\s+(?:right now|now|today|tonight|tomorrow|currently|at the moment|this (?:morning|afternoon|evening|week)|"
                    r"like|outside|please))*\s*[?.!]*$", re.I)
_NOT_PLACE = {"here", "my area", "my town", "my city", "town", "the area", "outside", "today", "tomorrow", "now",
              "right now", "the morning", "the afternoon", "the evening", "tonight", "a bit", "celsius", "fahrenheit"}


def parse_weather_request(text: str) -> dict | None:
    """{'place': str, 'when': 'now'|'tomorrow'} for a plain weather question, else None."""
    text = " ".join(str(text).split())
    if len(text) > 110 or not _ASK.search(text):
        return None
    if re.search(r"\b(remind|schedule|add|plan|if|when it|search|look up|yesterday|last (?:week|year)|next week|"
                 r"weekend|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", text, re.I):
        return None                                  # more than a simple "what is it like" question
    place = ""
    m = _PLACE.search(text)
    if m:
        place = m.group(1).strip(" ,")
        if place.lower() in _NOT_PLACE or _ASK.search(place):
            place = ""
    return {"place": place, "when": "tomorrow" if re.search(r"\btomorrow\b", text, re.I) else "now"}
