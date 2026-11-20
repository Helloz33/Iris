"""Weather: plain questions are recognised, places are understood, answers are one sentence,
and replies lose any markdown. The weather service itself is replaced with fixed answers.
Run:  python tests/test_weather.py"""
import sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paths
paths.use_data_root(tempfile.mkdtemp())
import Config
from Tools import weather as W
import Agent, QuickPaths

P = W.parse_weather_request
assert P("what is the temperature in Baden PA right now") == {"place": "Baden PA", "when": "now"}
assert P("what's the weather in Tokyo tomorrow?") == {"place": "Tokyo", "when": "tomorrow"}
assert P("what's the weather like") == {"place": "", "when": "now"}
assert P("how cold is it outside") == {"place": "", "when": "now"}
assert P("do I need a jacket today") == {"place": "", "when": "now"}
assert P("is it going to rain tomorrow")["when"] == "tomorrow"
for text in ("remind me to check the weather at 5", "what time is it", "search for the weather history of Baden",
             "add a study session at 3 pm", "what was the temperature yesterday"):
    assert P(text) is None, text

assert W.split_place("Baden PA") == ("Baden", "Pennsylvania")
assert W.split_place("Baden, Pennsylvania") == ("Baden", "Pennsylvania")
assert W.split_place("Fargo North Dakota") == ("Fargo", "North Dakota")
assert W.split_place("Tokyo") == ("Tokyo", "")
assert W.split_place("Paris, France") == ("Paris", "France")

calls = []
def fake_get(url, params):
    calls.append((url, params))
    if url == W.GEOCODE:
        return {"results": [
            {"name": "Baden", "admin1": "Aargau", "country": "Switzerland", "country_code": "CH", "latitude": 47.47, "longitude": 8.31},
            {"name": "Baden", "admin1": "Pennsylvania", "country": "United States", "country_code": "US", "latitude": 40.63, "longitude": -80.23},
        ]} if params["name"] == "Baden" else {}
    return {"current": {"temperature_2m": 47.6, "apparent_temperature": 42.1, "weather_code": 3, "wind_speed_10m": 9},
            "daily": {"weather_code": [61, 2, 0], "temperature_2m_max": [51.2, 44.0, 40.1],
                      "temperature_2m_min": [38.4, 30.9, 28.0], "precipitation_probability_max": [60, 10, 0]}}
W._get = fake_get

now = W.get_weather("Baden PA")
assert now == ("It is 48°F and overcast in Baden, Pennsylvania right now (feels like 42°F). "
               "Today: light rain, with a high of 51°F and a low of 38°F, 60% chance of rain or snow."), now
assert calls[-1][1]["temperature_unit"] == "fahrenheit" and calls[-1][1]["latitude"] == 40.63    # the US Baden
swiss = W.get_weather("Baden")
assert "°C" in swiss and "Aargau" in swiss and calls[-1][1]["temperature_unit"] == "celsius"
assert W.get_weather("Baden, PA", "tomorrow") == "Tomorrow in Baden, Pennsylvania: partly cloudy, with a high of 44°F and a low of 31°F."
assert W.get_weather("Nowhereville").startswith("Error: the weather service does not know")
assert W.get_weather("Baden, Texas").startswith("Error: the weather service does not know")

# No place said: ask once, or use the home place when it is set.
Config.HOME_PLACE = ""
assert QuickPaths._quick_weather("what's the weather like").startswith("Which town?")
assert W.get_weather("").startswith("Error: no place")
Config.HOME_PLACE = "Baden, PA"
assert QuickPaths._quick_weather("what's the weather like").startswith("It is 48°F")
assert QuickPaths.quick_reply("what is the temperature in Baden PA right now").startswith("It is 48°F and overcast in Baden, Pennsylvania")

# The service being down is said plainly, with no instructions for the model leaking into speech.
def down(url, params):
    raise OSError("<urlopen error timed out>")
W._get = down
assert QuickPaths._quick_weather("weather in Baden PA") == "the weather service took too long to answer."

# Markdown and emoji are removed from model replies; code and plain text are left alone.
messy = "Based on the data for **Baden, PA**:\n### \U0001F4CD Location Overview\n* **Status:** A borough\n- Population: 3,831"
assert Agent.tidy_reply(messy) == "Based on the data for Baden, PA:\nLocation Overview\nStatus: A borough\nPopulation: 3,831"
assert Agent.tidy_reply("It is 5 * 3 = 15, sir.") == "It is 5 * 3 = 15, sir."
assert Agent.tidy_reply("Here:\n```python\nprint('**hi**')\n```") == "Here:\n```python\nprint('**hi**')\n```"
assert Agent.tidy_reply("Saved hello_world.py and my_notes.txt.") == "Saved hello_world.py and my_notes.txt."
print("PASS weather")
