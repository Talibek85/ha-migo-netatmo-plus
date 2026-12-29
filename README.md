# MiGo (Netatmo) Plus – Home Assistant

🇵🇱 [Polski](#polski) · 🇬🇧 [English](#english)

## English

An extended version of [tomahoax/ha-migo-netatmo](https://github.com/tomahoax/ha-migo-netatmo) 1.0.0.
All the groundwork is theirs; this version adds more read-only data and removes calls that Home Assistant has deprecated.

**Works only with MiGo on the Netatmo cloud.** It does not work with MiGo Link / myVAILLANT: use [mypyllant](https://github.com/signalkraft/mypyllant-component) for those.

**Tested on one installation only:** Saunier Duval Thelia Condens, underfloor heating, Home Assistant 2026.12.4. Reports from other boilers are welcome.

### What it adds

Each sensor appears only if your account reports the value.

- boiler water pressure, "refill water" and "maintenance due" flags
- flow temperature MiGo requests from the boiler
- heating curve slope, learned shift, flow temperature calculated from the curve, and its maximum
- the house model MiGo has learned: gain, times, lags, date of the last computation
- heating algorithm and heating type
- heating runs today, short runs, average length (an estimate: the cloud gives one sample per 10 minutes)

![Example values](docs/example_en.png)

### What it cannot do

The cloud does not provide the *measured* flow and return temperatures or burner modulation, so they are not here.

### Installation

It uses the same domain as the original (`migo_netatmo`), so it **replaces** it. You cannot run both.

1. Make a Home Assistant backup.
2. In HACS: three dots → *Custom repositories* → paste this repository's address, type *Integration*. If the original is installed through HACS, remove its download there first; leave the integration itself configured.
   Or by hand: copy `custom_components/migo_netatmo` into your `config/custom_components`.
3. Restart Home Assistant.
4. If MiGo was not configured yet: *Settings → Devices & services → Add integration → MiGo*, and sign in with your MiGo account.

Requires Home Assistant 2026.12 or newer.

### Good to know

- Unofficial. Not affiliated with Saunier Duval, Vaillant or Netatmo. The cloud may change or block it at any time.
- The code of this extension was written with the help of AI (Claude) and checked on a real installation.
- Before you attach a diagnostics file to an issue, look through it for private data.

## Polski

Rozszerzona wersja [tomahoax/ha-migo-netatmo](https://github.com/tomahoax/ha-migo-netatmo) 1.0.0.
Cała podstawa to praca autora oryginału. Ta wersja dodaje więcej danych do odczytu i usuwa wywołania, które Home Assistant wycofuje.

**Działa tylko z MiGo na chmurze Netatmo.** Nie działa z MiGo Link ani myVAILLANT: do nich jest [mypyllant](https://github.com/signalkraft/mypyllant-component).

**Sprawdzona tylko na jednej instalacji:** Saunier Duval Thelia Condens, podłogówka, Home Assistant 2026.12.4. Chętnie przyjmę informacje z innych kotłów.

### Co dodaje

Czujnik pojawia się tylko wtedy, gdy Twoje konto podaje daną wartość.

- ciśnienie wody w kotle, prośba o dolanie wody, zgłoszenie przeglądu
- temperatura zasilania, której MiGo żąda od kotła
- krzywa grzewcza, jej wyuczone przesunięcie, zasilanie wyliczone z krzywej i jego maksimum
- model domu, którego MiGo się nauczyło: wzmocnienie, czasy, opóźnienia, data ostatniego przeliczenia
- algorytm i rodzaj ogrzewania
- liczba włączeń grzania dziś, krótkie włączenia i średni czas (to szacunek: chmura daje jedną próbkę na 10 minut)

![Wartości przykładowe](docs/example_pl.png)

### Czego nie potrafi

Chmura nie podaje *zmierzonej* temperatury zasilania i powrotu ani mocy palnika, więc tego tu nie ma.

### Instalacja

Używa tej samej domeny co oryginał (`migo_netatmo`), więc go **zastępuje**. Obu naraz mieć nie można.

1. Zrób kopię zapasową Home Assistanta.
2. W HACS: trzy kropki → *Niestandardowe repozytoria* → wklej adres tego repozytorium, typ *Integracja*. Jeśli oryginał jest zainstalowany przez HACS, najpierw usuń tam jego pliki; samej skonfigurowanej integracji nie usuwaj.
   Albo ręcznie: skopiuj `custom_components/migo_netatmo` do `config/custom_components`.
3. Uruchom Home Assistanta ponownie.
4. Jeśli MiGo nie było jeszcze dodane: *Ustawienia → Urządzenia i usługi → Dodaj integrację → MiGo* i zaloguj się kontem MiGo.

Wymaga Home Assistanta 2026.12 lub nowszego.

### Warto wiedzieć

- Projekt nieoficjalny, niezwiązany z Saunier Duval, Vaillant ani Netatmo. Chmura może się zmienić albo go zablokować.
- Kod rozszerzenia powstał z pomocą AI (Claude) i został sprawdzony na prawdziwej instalacji.
- Zanim dołączysz plik diagnostyczny do zgłoszenia, przejrzyj go pod kątem prywatnych danych.

## License / Licencja

MIT, see [LICENSE](LICENSE). Based on the work of tomahoax and the earlier authors named there.
