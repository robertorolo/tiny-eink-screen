# Tiny e-ink dashboard (Pico W)

A Raspberry Pi Pico W drives a Waveshare 2.13" e-Paper HAT (black/red, V4) and
shows a small personal dashboard, refreshed every 2 minutes:

- **BTC / USD** price and 24 h change (CoinGecko)
- **Weather** in Nemours, France (OpenWeatherMap)
- **Next train** from Nemours–Saint-Pierre to Paris Gare de Lyon
  (Train Nomade API, SNCF open data)

## Hardware

| Part | Notes |
| --- | --- |
| Raspberry Pi Pico W | RP2040 + Wi-Fi, runs MicroPython 1.19+ |
| Waveshare 2.13" e-Paper HAT (B, V4) | 250 × 122 px, black + red |

The driver uses the HAT's default Pico pinout:

| Signal | GPIO |
| --- | --- |
| RST | 12 |
| DC | 8 |
| CS | 9 |
| BUSY | 13 |
| SPI1 SCK | 10 |
| SPI1 MOSI | 11 |

## Display

Three bands, each with a large value drawn at 3× the built-in 8×8 font so it
can be read from a couple of metres away:

| Band | Large value | Small text |
| --- | --- | --- |
| Bitcoin | price | 24 h change (red when negative) |
| Weather | temperature | sky description |
| Train | next departure time | voie, punctuality, feed update time |

Humidity, wind, the second train and the source notes were dropped to keep the
panel uncluttered.

## Setup

1. Flash MicroPython for the Pico W (tested with 1.19.1).
2. Copy `secrets.example.py` to `secrets.py` and fill in your Wi-Fi credentials
   and an [OpenWeatherMap API key](https://openweathermap.org/api).
3. Upload these files to the Pico, keeping the root layout:

   ```
   main.py
   epd2in13bv4.py
   secrets.py
   ```

   With [Thonny](https://thonny.org): open each file and use
   *File → Save to Raspberry Pi Pico*. Or with `mpremote`:

   ```sh
   mpremote cp main.py epd2in13bv4.py secrets.py :
   mpremote reset
   ```

The board starts the dashboard automatically on boot.

## Why the train section used to be hit-or-miss

The old code printed `NO TRAIN DATA` for *any* empty result, and several very
different situations produced an empty result:

- **Nothing in the API window.** The station endpoint only returns passages
  from 30 minutes before to 3 hours after the last poll. Late at night, and
  during service gaps, no Paris-bound train is in that window, so the list is
  legitimately empty.
- **Stale upstream feed.** When the SNCF real-time source stalls, Train Nomade
  keeps serving its last snapshot. `maintenant_s` keeps advancing while the
  passages do not, so every candidate ends up "in the past" and the list
  becomes empty.
- **A single failed request.** The code retried only twice with no timeout and
  treated a network hiccup the same as "no trains".

The rewrite:

- retries each API call 3 times with a timeout and `gc.collect()` between tries;
- compares `verifie_le` with `maintenant_s` to detect a stalled feed;
- keeps the last good departures on screen (marked `OLD`) instead of blanking
  them after a transient failure;
- distinguishes `NO TRAINS NEXT 3H` (successful call, empty window) from
  `TRAIN DATA OFFLINE` (all attempts failed);
- matches the destination UIC numerically and no longer requires the
  `suburbanRailway` category, which dropped valid TER replacements.

## Notes

- The screen does a full refresh every 2 minutes; e-paper panels dislike very
  frequent full refreshes, so do not lower `REFRESH_S` much.
- CoinGecko's free endpoint and OpenWeatherMap can rate-limit; failures are
  shown per section and do not stop the dashboard.
- `secrets.py` is git-ignored. Never commit real credentials or API keys.

## Data sources

- Train data: SNCF open data (SIRI Lite, ODbL) via
  [Train Nomade](https://www.trainnomade.fr/), retrieved from
  `https://api.trainnomade.fr/gare/87684126.json`.
- Weather: [OpenWeatherMap](https://openweathermap.org/).
- Bitcoin price: [CoinGecko](https://www.coingecko.com/).
- Display driver: Waveshare `Pico_ePaper-2.13-B_V4` demo code.
