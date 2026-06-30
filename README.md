# ViceInter — interní organizační systém

Webová aplikace pro tým postavená čistě na Django (bez těžkých frameworků).
Frontend je v HTML/CSS s lehkým vanilla JavaScriptem pro drag & drop na kanban
tabuli.

## Co aplikace umí

- **Projekty** — každý projekt má vlastní sdílenou kanban tabuli se sloupci
  (výchozí: *K udělání / Probíhá / Hotovo*). Sloupce lze přidávat.
- **Úkoly** — přiřaditelné konkrétním uživatelům, s prioritou, termínem,
  popisem a stavem. Stav úkolu = sloupec, ve kterém leží. Karty se přesouvají
  myší (drag & drop) a změna se ukládá přes AJAX.
- **Uživatelé a role** — globální role `admin / manažer / člen` na profilu,
  navíc role v rámci projektu (`vedoucí / člen`) přes model `Membership`.
- **Klienti** — manažer eviduje klienty a propojuje je s projekty.
- **Leady** — scraper firem ze [zivefirmy.cz](https://www.zivefirmy.cz) ukládá
  poptávky (leady) s deduplikací. Lead lze odbavit (stav, vlastník, poznámky) a
  jedním kliknutím **převést na klienta**. Dostupné jen manažerům a adminům.
  Při dávkovém exportu se k leadu uloží **e-mail účtu, ze kterého byl osloven**
  (e-mail přihlášeného uživatele).
- **Firmy (mandanti)** — systém je víceklientský: každý uživatel patří do jedné
  **firmy** a vidí jen klienty, projekty a úkoly své firmy. **Provozovatel**
  (Django superuser) stojí nad všemi firmami a vidí všechno. Leady jsou naopak
  **společný pool** napříč firmami. Firmy spravuje provozovatel na stránce
  *Firmy* (vytvoření, úprava, přiřazení uživatelů).
- **Statistiky** — stránka *Statistiky* shrnuje pipeline leadů (podle stavu,
  míra konverze) a — v rámci firmy přihlášeného uživatele — klienty a úkoly
  (podle priority). Provozovatel navíc vidí rozpad podle jednotlivých firem.
- **Poznámky k úkolům** — u každého úkolu mohou členové týmu přidávat
  **poznámky** (komentáře), které se zobrazují jako chronologické vlákno.

## Datový model

```
Organization (Firma) ─1:N─ Profile  uživatelé firmy (provozovatel = bez firmy)
User (auth) ─1:1─ Profile            globální role (admin/manager/member)
Organization ─1:N─ Client            klienti patří firmě (izolováno)
Organization ─1:N─ Project           projekty patří firmě (izolováno)
Client ─N:1─ User                    odpovědný manažer (account_manager)
Lead  ─N:1─ Client                   převedený lead → klient (converted_client)
Project ─N:1─ Client                 projekt může sloužit jednomu klientovi
Project ─1:1─ Board                  každý projekt = jedna tabule
Board ─1:N─ Column                   sloupce tabule
Column ─1:N─ Task                    úkoly v sloupci (stav = sloupec)
Task ─N:1─ User                      přiřazený řešitel (assignee)
Task ─1:N─ TaskComment ─N:1─ User    poznámky uživatelů k úkolu
Project ─M:N─ User  přes  Membership  tým + role v projektu
```

**Viditelnost (multi-tenancy):** klienti, projekty a úkoly jsou izolované podle
firmy (`organization`). Uživatel vidí jen svou firmu; provozovatel (superuser,
bez firmy) vidí vše. **Leady jsou společný pool** — nemají `organization` a vidí
je manažeři/admini všech firem i provozovatel. Lead navíc nese pole
`contacted_from_email` (e-mail účtu, ze kterého byl osloven), které se vyplní
při dávkovém exportu.

Modely najdete v `core/models.py` a `accounts/models.py`.

## Role a oprávnění

| Akce                              | Admin | Manažer | Člen |
|-----------------------------------|:-----:|:-------:|:----:|
| Správa klientů                    | ✅ | ✅ | — |
| Vytvoření / úprava projektu       | ✅ | ✅ | vedoucí projektu |
| Přidávání členů, sloupců          | ✅ | ✅ | vedoucí projektu |
| Zobrazení projektu / tabule       | ✅ | ✅ | jen vlastní projekty |
| Vytváření a přesun úkolů          | ✅ | ✅ | členové projektu |

Logika je centralizovaná v `core/permissions.py`.

## Leady a scraper

Scraper firem ze zivefirmy.cz (původně samostatný `LadaScraper`) je integrovaný
do aplikace. Parsovací logika je v `core/scraper.py`, zapisuje do modelu `Lead`
se stejnou deduplikací jako originál (IČO > ID firmy > normalizovaný název + PSČ)
a re-crawl nikdy nepřepíše pracovní pole leadu (stav, poznámky, vlastník).

```powershell
# Z příkazové řádky (výchozí výpis, stránky 1–3)
python manage.py scrape_leads --from-page 1 --to-page 3

# Konkrétní kategorie
python manage.py scrape_leads "https://www.zivefirmy.cz/auto-moto_t897/" --to-page 5

# Jediný profil firmy
python manage.py scrape_leads "https://www.zivefirmy.cz/nazev_f123456" --single
```

Z webu: **Leady → „Načíst firmy“** (spustí scraping synchronně). Lead pak
otevřete, nastavíte stav/vlastníka a tlačítkem **Převést na klienta** z něj
vznikne klient s předvyplněnými kontakty (IČO, adresa, web a obory se přenesou
do poznámek).

Seznam leadů lze tlačítkem **Export do CSV** stáhnout jako tabulku — export
respektuje aktuální hledání i filtr stavu. CSV je v UTF-8 s BOM a středníkem
jako oddělovačem, takže se v českém Excelu otevře správně.

Pro práci s telefonisty slouží **dávkový export**: zadáte počet a tlačítkem
**Exportovat dávku** stáhnete daný počet dosud nekontaktovaných leadů (stav
*Nový*, nejstarší první) a ty se zároveň označí jako *Kontaktován*. Další dávka
tak vždy obsahuje nové leady, ne ty už rozdané (obdoba `--export-new --limit`).

## Spuštění (Windows / PowerShell)

```powershell
# 1) volitelně virtuální prostředí
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2) závislosti
pip install -r requirements.txt

# 3) databáze
python manage.py migrate

# 4a) buď demo data (uživatelé, klienti, projekty, úkoly)
python manage.py seed_demo

# 4b) nebo vlastní superuživatel
python manage.py createsuperuser

# 5) vývojový server
python manage.py runserver
```

Aplikace běží na <http://127.0.0.1:8000/>.

### Demo přihlášení (po `seed_demo`)

Heslo u všech účtů: **`heslo1234`**

| Uživatel  | Firma          | Role          |
|-----------|----------------|---------------|
| `admin`   | —              | provozovatel (superuser, vidí vše) |
| `manazer` | Studio Alfa    | manažer       |
| `eva`     | Studio Alfa    | člen          |
| `petr`    | Studio Alfa    | člen          |
| `jana`    | Agentura Beta  | manažer       |
| `tomas`   | Agentura Beta  | člen          |

Přihlaste se jako `manazer` a `jana` ve dvou prohlížečích — uvidíte, že každá
firma má vlastní klienty/projekty/úkoly, ale stejný seznam leadů. `admin` vidí
obojí napříč firmami.

## Testy

```powershell
python manage.py test
```

Testy pokrývají automatické vytvoření profilu/tabule, vazbu *stav = sloupec*
a klíčová oprávnění (kdo smí vytvořit projekt, vidět tabuli, přesouvat úkoly).

## Struktura projektu

```
viceinter/        nastavení projektu (settings, urls, wsgi)
accounts/         Profile, role, registrace, profil uživatele
core/             Client, Project, Board, Column, Task, Membership, Lead + pohledy
core/scraper.py   scraper zivefirmy.cz → Lead (deduplikace, převod na klienta)
templates/        HTML šablony (base + jednotlivé stránky)
static/css/       jeden stylesheet, bez CSS frameworku
static/js/        kanban.js — drag & drop
```
"# cartel" 
