# Pico e-ink dashboard
#
# Pulls the Bitcoin price (CoinGecko), the weather in Nemours (OpenWeatherMap)
# and the next trains to Paris Gare de Lyon (Train Nomade API) and draws them
# on a Waveshare 2.13" e-Paper HAT (black/red) in landscape mode.
#
# Fill in secrets.py (see secrets.example.py) before running.

import gc

import network
import urequests
import utime

from epd2in13bv4 import EPD_2in13_B_V4_Landscape
from secrets import SSID, PASSWORD, WEATHER_API_KEY

# --- Configuration ----------------------------------------------------------

REFRESH_S = 120          # seconds between two screen updates
HTTP_TIMEOUT_S = 15      # per-request timeout
HTTP_TRIES = 3           # attempts per API call

# Paris - Gare de Lyon (UIC code)
PARIS_UIC = 87686006

HEADERS = {
    "User-Agent": "PicoEInkWidget/1.0 (personal dashboard)",
    "Accept": "application/json",
}

BTC_URL = (
    "https://api.coingecko.com/api/v3/simple/price"
    "?ids=bitcoin&vs_currencies=usd&include_24hr_change=true"
)
WEATHER_URL = (
    "https://api.openweathermap.org/data/2.5/weather"
    "?q=Nemours,FR&units=metric&appid=" + WEATHER_API_KEY
)
TRAIN_URL = "https://api.trainnomade.fr/gare/87684126.json"

wlan = network.WLAN(network.STA_IF)
wlan.active(True)


# --- Helpers ----------------------------------------------------------------

def to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def hhmm(seconds):
    seconds %= 86400
    return "%02d:%02d" % (seconds // 3600, (seconds // 60) % 60)


def iso_clock(text):
    """'2026-12-11T17:42:03+01:00' -> 63483 (seconds since midnight, Paris)."""
    try:
        return int(text[11:13]) * 3600 + int(text[14:16]) * 60 + int(text[17:19])
    except (TypeError, ValueError, IndexError):
        return None


# --- Network ----------------------------------------------------------------

def wifi_ready():
    if wlan.isconnected():
        return True
    for _ in range(25):
        if wlan.isconnected():
            return True
        utime.sleep(1)
    return False


def wifi_connect():
    if wlan.isconnected():
        return True
    try:
        wlan.connect(SSID, PASSWORD)
    except OSError:
        pass  # a connection attempt is already in progress
    return wifi_ready()


def fetch_json(url):
    """GET a JSON document, retrying a few times and freeing memory between tries."""
    last = "no attempt"
    for attempt in range(HTTP_TRIES):
        gc.collect()
        resp = None
        try:
            resp = urequests.get(url, headers=HEADERS, timeout=HTTP_TIMEOUT_S)
            if resp.status_code == 200:
                return resp.json()
            last = "HTTP %d" % resp.status_code
        except Exception as e:
            last = str(e)
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass
        if attempt + 1 < HTTP_TRIES:
            utime.sleep(2 + 2 * attempt)
    raise OSError(last)


# --- Data sources -----------------------------------------------------------

def get_btc():
    data = fetch_json(BTC_URL)
    bitcoin = data.get("bitcoin") or {}
    return float(bitcoin["usd"]), float(bitcoin.get("usd_24h_change", 0))


def get_weather():
    data = fetch_json(WEATHER_URL)
    main = data["main"]
    return (
        float(main["temp"]),
        int(main["humidity"]),
        data["weather"][0]["description"],
        float(data["wind"]["speed"]),
    )


def get_next_trains():
    """Return the next departures towards Paris, with feed freshness."""
    data = fetch_json(TRAIN_URL)
    now = to_int(data.get("maintenant_s"))
    stamp = data.get("verifie_le", "")[11:16]

    # The API rewrites the file every ~2 min; if the timestamp is much older
    # the upstream SNCF feed has stalled and the passages are not trustworthy.
    checked = iso_clock(data.get("verifie_le", ""))
    stale = bool(now) and checked is not None and (now - checked) % 86400 > 900

    departures = []
    for p in data.get("passages", ()):
        # Only real departures: an arrival has no "d", and "p" means the
        # train has already left. "an" = cancelled, "x" = stop removed.
        if "d" not in p or p.get("p") or p.get("an") or p.get("x"):
            continue
        # Direction: the train must terminate in Paris (Gare de Lyon).
        if to_int(p.get("de"), -1) != PARIS_UIC:
            continue

        delay = to_int(p.get("rd"))
        eta = to_int(p.get("d")) + delay
        if eta <= now:
            continue
        departures.append(
            {
                "time": hhmm(to_int(p.get("d"))),
                "eta": eta,
                "delay": delay,
                "voie": str(p.get("v", "-")),
            }
        )

    departures.sort(key=lambda t: t["eta"])
    return {"trains": departures[:2], "stamp": stamp, "stale": stale}


# --- Rendering --------------------------------------------------------------

def fit(s, n):
    if len(s) <= n:
        return s
    return s[: n - 1] + "."


def money(v):
    s = str(int(v))
    out = ""
    for i, ch in enumerate(s):
        if i and (len(s) - i) % 3 == 0:
            out += " "
        out += ch
    return "$" + out


def chip(fb, x, y, s):
    w = len(s) * 8 + 4
    fb.fill_rect(x, y, w, 12, 0x00)
    fb.text(s, x + 2, y + 2, 0xFF)
    return w


def draw(epd, btc, weather, trains_state):
    black = epd.imageblack
    red = epd.imagered
    black.fill(0xFF)
    red.fill(0xFF)

    # Bitcoin
    black.text("BTC / USD (CG)", 4, 10, 0x00)
    if btc is None:
        chip(black, 4, 20, "BTC UNAVAILABLE")
    else:
        price, change = btc
        w = chip(black, 4, 20, money(price))
        sign = "+" if change >= 0 else "-"
        txt = "%s%.2f%% 24h" % (sign, abs(change))
        if change < 0:
            red.text(txt, 6 + w, 22, 0x00)
        else:
            black.text(txt, 6 + w, 22, 0x00)

    black.hline(0, 36, 250, 0x00)

    # Weather
    black.text("WEATHER - NEMOURS", 4, 40, 0x00)
    if weather is None:
        chip(black, 4, 50, "WEATHER UNAVAILABLE")
    else:
        temp, hum, desc, wind = weather
        chip(black, 4, 50, "%.1fC" % temp)
        black.text(fit(desc, 18), 46, 52, 0x00)
        black.text("RH %d%% WIND %.1f m/s OWM" % (hum, wind), 46, 62, 0x00)

    black.hline(0, 74, 250, 0x00)

    # Next trains
    black.text("TRAINS -> PARIS", 4, 78, 0x00)
    trains = trains_state["list"]
    stamp = trains_state["stamp"]
    if stamp:
        label = ("OLD " if trains_state["old"] else "UPD ") + stamp
        black.text(label, 250 - len(label) * 8 - 2, 78, 0x00)

    if trains:
        for i, t in enumerate(trains):
            y = 88 + i * 15
            chip(black, 4, y, t["time"])
            black.text("VOIE " + t["voie"], 56, y + 2, 0x00)
            if t["delay"] >= 60:
                red.text("+%dm" % (t["delay"] // 60), 110, y + 2, 0x00)
            elif t["delay"] <= -60:
                red.text("%dm" % (t["delay"] // 60), 110, y + 2, 0x00)
            else:
                black.text("ON TIME", 110, y + 2, 0x00)
    elif trains_state["ok"]:
        chip(black, 4, 88, "NO TRAINS NEXT 3H")
    else:
        chip(black, 4, 88, "TRAIN DATA OFFLINE")

    epd.display()


# --- Main loop --------------------------------------------------------------

def main():
    if not wifi_connect():
        print("Wi-Fi connection failed")

    epd = EPD_2in13_B_V4_Landscape()
    epd.Clear(0xFF, 0xFF)

    # Last good train list, kept so a transient API failure does not blank
    # the train section.
    trains_state = {"list": [], "stamp": "", "old": False, "ok": False}

    while True:
        try:
            if not wifi_connect():
                raise OSError("no wifi")

            try:
                btc = get_btc()
            except Exception as e:
                print("btc:", e)
                btc = None

            try:
                weather = get_weather()
            except Exception as e:
                print("weather:", e)
                weather = None

            try:
                info = get_next_trains()
                trains_state["ok"] = True
                trains_state["stamp"] = info["stamp"]
                if info["trains"]:
                    trains_state["list"] = info["trains"]
                    trains_state["old"] = info["stale"]
                elif not info["stale"]:
                    # Genuinely no departure in the API window (e.g. at night).
                    trains_state["list"] = []
                    trains_state["old"] = False
                else:
                    trains_state["old"] = bool(trains_state["list"])
            except Exception as e:
                print("train:", e)
                trains_state["ok"] = False
                trains_state["old"] = bool(trains_state["list"])

            gc.collect()
            draw(epd, btc, weather, trains_state)
            print("ok, free:", gc.mem_free())
        except Exception as e:
            print("loop:", e)
        utime.sleep(REFRESH_S)


if __name__ == "__main__":
    main()
