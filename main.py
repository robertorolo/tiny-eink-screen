# Pico e-ink dashboard
#
# Pulls the Bitcoin price (CoinGecko), the weather in Nemours (OpenWeatherMap)
# and the next trains to Paris Gare de Lyon (Train Nomade API) and draws them
# on a Waveshare 2.13" e-Paper HAT (black/red) in landscape mode.
#
# Fill in secrets.py (see secrets.example.py) before running.

import gc

import framebuf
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

# The 2.13" panel shows 122 of the 128 rows the driver rounds up to, and the
# 6 rounding rows fall outside the visible area at the top. The layout is
# offset so the drawn block sits centred in the 122 visible rows (~6 px of
# margin above and below the ink).
TOP = 10

_font = framebuf.FrameBuffer(bytearray(8), 8, 8, framebuf.MONO_HLSB)


def fit(s, n):
    if len(s) <= n:
        return s
    cut = s[: n + 1]
    space = cut.rfind(" ")
    if space > 0:
        return cut[:space]
    return s[: n - 1] + "."


def money(v):
    s = str(int(v))
    out = ""
    for i, ch in enumerate(s):
        if i and (len(s) - i) % 3 == 0:
            out += " "
        out += ch
    return "$" + out


def right_x(s, scale=1, margin=4):
    return 250 - len(s) * 8 * scale - margin


def big_text(fb, s, x, y, color, scale=2):
    """Draw text scaled up, using the built-in 8x8 font as the master."""
    advance = 8 * scale - (scale - 1)  # keep the letter gap at ~1px
    for i, ch in enumerate(s):
        _font.fill(0)
        _font.text(ch, 0, 0, 1)
        ox = x + i * advance
        for py in range(8):
            row = y + py * scale
            for px in range(8):
                if _font.pixel(px, py):
                    fb.fill_rect(ox + px * scale, row, scale, scale, color)


def draw(epd, btc, weather, trains_state):
    black = epd.imageblack
    red = epd.imagered
    black.fill(0xFF)
    red.fill(0xFF)

    # Bitcoin
    black.text("BTC / USD", 4, 2 + TOP, 0x00)
    if btc is None:
        big_text(black, "N/A", 4, 10 + TOP, 0x00, 3)
    else:
        price, change = btc
        text = money(price)
        big_text(black, text, 4, 10 + TOP, 0x00, 3 if len(text) <= 9 else 2)
        pct = "%+.1f%%" % change
        (red if change < 0 else black).text(pct, right_x(pct), 2 + TOP, 0x00)

    black.hline(0, 40 + TOP, 250, 0x00)

    # Weather
    black.text("NEMOURS", 4, 44 + TOP, 0x00)
    if weather is None:
        black.text("UNAVAILABLE", right_x("UNAVAILABLE"), 44 + TOP, 0x00)
        big_text(black, "--.-C", 4, 52 + TOP, 0x00, 3)
    else:
        temp, _hum, desc, _wind = weather
        desc = fit(desc.upper(), 22)
        black.text(desc, right_x(desc), 44 + TOP, 0x00)
        big_text(black, "%.1fC" % temp, 4, 52 + TOP, 0x00, 3)

    black.hline(0, 80 + TOP, 250, 0x00)

    # Next train
    black.text("NEXT TRAIN", 4, 82 + TOP, 0x00)
    if trains_state["stamp"]:
        label = ("OLD " if trains_state["old"] else "") + trains_state["stamp"]
        black.text(label, right_x(label), 82 + TOP, 0x00)

    trains = trains_state["list"]
    if trains:
        t = trains[0]
        big_text(black, t["time"], 4, 92 + TOP, 0x00, 3)
        black.text("VOIE " + t["voie"], 132, 94 + TOP, 0x00)
        if t["delay"] >= 60:
            red.text("+%dm" % (t["delay"] // 60), 132, 105 + TOP, 0x00)
        elif t["delay"] <= -60:
            red.text("%dm" % (t["delay"] // 60), 132, 105 + TOP, 0x00)
        else:
            black.text("ON TIME", 132, 105 + TOP, 0x00)
    elif trains_state["ok"]:
        big_text(black, "NONE NEXT 3H", 4, 94 + TOP, 0x00, 2)
    else:
        big_text(black, "TRAIN OFFLINE", 4, 94 + TOP, 0x00, 2)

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
