# Tenderprofiel — website en scannerbeheer

Nederlandstalige website voor aanmelding en onboarding voor een gepersonaliseerde
TenderNed-scanner, met een afgeschermde beheeromgeving op `/beheer/`. De website
slaat uitvoerbare bedrijfsinstellingen en scanverzoeken op in Supabase; GitHub
Actions voert de Python-scanner uit. De naam Tenderprofiel en de
voorbeeldopdrachten zijn vervangbare pilotinhoud.

Zie de [centrale beheerhandleiding](../database/MANAGED_SCANNER.md) voor de
eenmalige activering, nieuwe bedrijven, planning, handmatige scans en e-mails.

## Snel starten op Windows

Installeer [Node.js 22 LTS of nieuwer](https://nodejs.org/) en
[pnpm](https://pnpm.io/installation). Voer in PowerShell uit:

```powershell
cd C:\Users\finza\Documents\tenderscan_HoB\tender-scanner-web
pnpm install --frozen-lockfile
if (-not (Test-Path .env.local)) { Copy-Item .env.example .env.local }
# Vul .env.local met de publieke project-URL en publishable/anon key uit Supabase.
pnpm dev
```

Als pnpm niet apart is geïnstalleerd, kun je na installatie van Node.js de
opdrachten uitvoeren met `npx.cmd --yes pnpm@11.25.0` in plaats van `pnpm`,
bijvoorbeeld `npx.cmd --yes pnpm@11.25.0 dev`. Open na installatie van Node.js
een nieuw PowerShell-venster zodat de opdrachten beschikbaar zijn.

Open http://127.0.0.1:3000. Zonder Supabase-configuratie werken de publieke pagina's;
accountacties tonen expliciet dat de omgeving nog niet is aangesloten. Er worden
geen accounts of opslag gesimuleerd in de echte applicatie.

De website heeft een eigen projectmap met eigen dependencies en lockfile. De
Python-scanner, database-inrichting en workflows staan in de bovenliggende
repository. Houd die samen beschikbaar voor de geïntegreerde beheerroute. De
website vereist geen uv; de Python-scanner gebruikt uv in GitHub Actions.

## Supabase inrichten

1. Open in [Supabase](https://supabase.com/dashboard) het project van de bestaande
   scanner. Website en scannerbeheer moeten dezelfde database gebruiken.
   Maak alleen voor een volledig nieuwe installatie een project aan. Bewaar het
   databasewachtwoord buiten Git.
2. Open SQL Editor en voer het volledige bestand
   `supabase/migrations/202611190001_initial.sql` één keer uit. Het is een
   versiegebonden migratie, geen herhaalbaar seed-script. Voer dit uit vóór de
   eerste registratie. De migratie maakt zeven tabellen, RLS, RPC's en een
   registratie-trigger aan. Maak in een bestaand project vooraf een back-up.
   Voer daarna ook `202611190002_cpv_catalog.sql` en
   `202611190003_cpv_selection.sql` en `202611230001_simplify_profile.sql` uit,
   in die volgorde. Voer in een bestaand project alleen de nog niet toegepaste migraties uit.
   De laatste migratie verwijdert de vervallen profielvelden en categorieën;
   publiceer aansluitend de bijbehorende websitecode.
   [CPV-upgrade en behoud van bestaande gegevens](docs/cpv.md).
3. Vul in `.env.local`:
   - `NEXT_PUBLIC_SUPABASE_URL`: de project-URL.
   - `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`: de **publishable** key of legacy
     `anon` key. Dit is bewust een publieke browsersleutel, beschermd door RLS.
   - `NEXT_PUBLIC_PRIVACY_EMAIL`: het echte contactadres van de beheerder.
   Gebruik hier **nooit** een `service_role` of `sb_secret_…` key.
   De buildcontrole weigert zulke sleutels expliciet. Zonder beide variabelen
   kun je alleen de publieke preview bouwen.
4. Authentication → Providers → Email: email/password inschakelen, **Confirm
   email aan**, minimaal 12 tekens als wachtwoordbeleid. Anonymous sign-in uit.
5. Authentication → URL Configuration:
   - Lokaal Site URL: `http://127.0.0.1:3000`.
   - Toegestane redirect: `http://127.0.0.1:3000/auth/callback/`.
   - Voeg ook `http://127.0.0.1:3000/auth/callback/?next=password` toe.
   - Voeg na deployment dezelfde twee URL's op je exacte HTTPS-domein toe.
   Gebruik voor productie geen brede wildcard naar onbekende previewdomeinen.
6. Stel eigen **SMTP** in via Authentication → Email/SMTP voordat je externe
   testers uitnodigt. De ingebouwde Supabase-maildienst is beperkt en stuurt
   standaard alleen naar geautoriseerde teamadressen. Gebruik een bestaande
   SMTP-server of een provider binnen diens gratis limieten; er is geen
   mailprovider ingebouwd of betaald account aangemaakt.
7. Gebruik de standaard bevestigings-/hersteltemplates met `ConfirmationURL`.
   De app gebruikt PKCE en `/auth/callback/` wisselt de code één keer om. Open
   verificatie- en herstellinks in dezelfde browser als de aanvraag.
8. Herstart `pnpm dev` na wijzigingen aan `.env.local`.

Controleer de verbinding met `pnpm check:connection`. Deze alleen-lezen controle
verifieert de publieke sleutel, e-mailinstellingen en anonieme toegangsweigeringen
voor de acht tabellen en vier RPC's. Hij maakt geen account aan en verstuurt
geen mail. Succes bewijst nog niet dat inloggen en opslaan als gebruiker werken.
Deze controle vervangt ook geen test van de nieuwe beheer-RPC's en scanneruitvoering.

Voor scannerbeheer zijn daarnaast `../database/001_scanner.sql` en
`../database/002_managed_settings.sql` nodig, plus een geverifieerd account in
`scanner.admins`. Geef in GitHub `MANAGED_SCANNER_ENABLED` de waarde `true` om
de centrale planner te activeren. Volg hiervoor de
[eenmalige activering](../database/MANAGED_SCANNER.md#eenmalige-activering).
Voer reeds toegepaste migraties niet opnieuw uit. Houd het schema `scanner`
privé; de browser gebruikt alleen de beveiligde beheer-RPC's.

Je kunt migraties ook met de [Supabase CLI](https://supabase.com/docs/guides/cli)
beheren. De Dashboard SQL Editor-route vereist lokaal geen Docker. Voor een
volledig lokale Supabase-stack is Docker Desktop met Linux-containers nodig.
De geautomatiseerde PostgreSQL-tests gebruiken PGlite en vereisen geen Docker.

## Wat werkt

- Responsive homepage, voorbeeldmail, FAQ en privacy-informatie.
- Registratie, e-mailverificatie, opnieuw aanvragen, login/logout en herstel.
- Acht onboardingstappen met expliciete conceptopslag en bewaren bij Verder.
- Volledige lokale Nederlandstalige CPV 2008-basiswoordenlijst: 9.454 codes,
  45 divisies, uitklapbare hiërarchie, zoeken en paginering.
- CPV-selecties met expliciete keuze voor alleen de code of inclusief alle
  onderliggende codes; afzonderlijke CPV-opmerkingen.
- Eén lijst met gewenste keywords toevoegen, wijzigen en verwijderen.
- Bulkimport van publicatie-ID's/URL's van eerdere deelnames, deduplicatie,
  originele invoer en optionele toelichting. Historische voorbeelden worden niet opgehaald.
- Optionele bedragen zijn `null`, niet nul, als ze leeg worden gelaten.
- Dashboard met volledig profiel, bewerken, e-mailvoorkeuren, status en datums.
- Eigen gegevensdownload en database-export voor de beheerder.
- Verwijderverzoek via het dashboard, handmatig af te handelen.
- Optimistische revisiecontrole en transactionele opslag van alle lijsten.
- Beheer van meerdere scannerbedrijven, planning, ophaalperiode, filters,
  AI-criteria en e-mailinstellingen via `/beheer/`.
- Overnemen van afgeronde klantprofielen als bewerkbaar scannerconcept.
- Scanverzoeken, uitvoeringsstatus en links naar GitHub-uitvoeringslogs.
- GitHub-scans met HTML-mail voor GO-resultaten bij AI aan, of voor
  filtermatches met het label **Niet door AI beoordeeld** bij AI uit.

Alleen bedrijfsnaam, bedrijfsomschrijving en ontvangstadres zijn nodig voor
afronding. Concepten mogen leeg zijn. Bewaar met **Tussentijds opslaan** of
**Bewaar en verder**; er is geen verborgen autosave of opslag van bedrijfsdata in
localStorage. Sessietokens worden door Supabase wel in browseropslag bewaard.
Een waarschuwing helpt bij het verlaten met niet-opgeslagen wijzigingen.

## Beheer en JSON-export

De CPV-selector gebruikt de officiële Nederlandse PIANOo-lijst (CPV 2008), met
9.454 basiscodes en 45 divisies. De bron-XLSX is meegeleverd; een importscript
genereert de lokale JSON en SQL-catalogus zonder extra Python-libraries. De
aanvullende woordenlijst is niet geïntegreerd. Zie [CPV-bron, herimport en
hiërarchie](docs/cpv.md). Voor offline verificatie van de generatie:

```powershell
uv run --no-project --python 3.11 scripts/import-cpv.py --check
```

De export is nu versie 3. Een exacte selectie exporteert één basiscode; een
selectie inclusief onderliggende codes exporteert alle betreffende basiscodes
expliciet, zodat de bestaande scanner ze exact kan matchen.

De beheerpagina `/beheer/` is alleen toegankelijk voor aangewezen, geverifieerde
beheerders. Zij kunnen bedrijfsinstellingen opslaan, klantprofielen overnemen en
scans aanvragen. De website bevat geen service-role key; de database controleert
de beheerrechten bij iedere beheer-RPC. Abonnementen en proefperioden worden nog
via Supabase Table Editor of SQL Editor beheerd.

De planner controleert iedere twee uur welke bedrijven een openstaand verzoek
hebben of volgens hun ingeschakelde planning aan de beurt zijn. **Scan aanvragen**
zet een verzoek klaar, ook bij gepauzeerde planning. Voor eerder oppakken kun je
in GitHub **Actions → Managed Tender Scan → Run workflow → main → Run workflow**
gebruiken. Ook deze handmatige start controleert alle bedrijven en start alleen
openstaande verzoeken en verschuldigde geplande scans; andere bedrijven kunnen
dus tegelijk worden opgepakt. Reeds succesvol afgeronde geplande scans worden
overgeslagen. AI en mail volgen de opgeslagen instellingen per bedrijf.

Zolang `MANAGED_SCANNER_ENABLED=true` blijven de oude bedrijfsworkflows hun scan
overslaan. Technische tests kunnen wel blijven draaien. Je computer en de lokale
website hoeven voor automatische scans niet aan te blijven. Zie de
[volledige gebruiksuitleg](../database/MANAGED_SCANNER.md#dagelijks-gebruik).

Voor nieuwe klanten neem je het afgeronde profiel over in een nieuw
scannerbedrijf en maak je een GitHub Environment met dezelfde bedrijfs-ID aan.
Dit vereist geen nieuwe workflow of codewijziging. De overname is een kopie:
latere klantwijzigingen worden pas actief na opnieuw overnemen en opslaan.

De volgende SQL-query's blijven beschikbaar voor databasebeheer en losse exports.

Zoek bedrijf en status:

```sql
select c.id, c.company_name, c.contact_email, s.onboarding_completed,
       b.status, s.updated_at
from public.companies c
join public.search_profiles s on s.company_id=c.id
join public.subscriptions b on b.company_id=c.id
order by s.updated_at desc;
```

Kopieer de bedrijfs-UUID en exporteer in SQL Editor:

```sql
select jsonb_pretty(public.admin_export_config('BEDRIJFS-UUID'::uuid)) as configuration;
```

Kopieer de inhoud van de `configuration`-cel naar een UTF-8 `.json`-bestand.
Gebruik niet zonder controle de CSV-exportknop: die exporteert een CSV-wrapper,
geen zelfstandig JSON-document. De exportfunctie is niet rechtstreeks uitvoerbaar
voor ingelogde gebruikers of anon; de beheeromgeving gebruikt een afzonderlijke
RPC met beheercontrole om klantprofielen over te nemen.
`docs/example-config.json` bevat uitsluitend fictie. Zie [exportcontract](docs/export.md).
Een losse export is niet het uitvoerbare scannerprofiel: neem het klantprofiel
in `/beheer/` over, controleer de instellingen en sla op. De centrale planner
leest vervolgens de opgeslagen scannerconfiguratie uit de database.

## Proefperiode handmatig activeren

`pending` → `submitted` wordt alleen bij bevestigde onboarding gezet. Andere
statuswijzigingen zijn voor de beheerder. Activeren met 14 dagen:

```sql
update public.subscriptions
set status='active', activated_at=now(), trial_started_at=now(),
    trial_ends_at=now()+interval '14 days'
where company_id='BEDRIJFS-UUID'::uuid;
```

Je kunt datums aanpassen in Table Editor. Voor stoppen:

```sql
update public.subscriptions set status='expired'
where company_id='BEDRIJFS-UUID'::uuid;
-- of status='disabled' om profielwijzigingen te blokkeren.
```

Er is geen automatische activering, verlopen-job, betaling of verlenging. Het
dashboard benoemt een verstreken einddatum ook als de beheerder de status nog
niet naar expired heeft gezet. Zelf aanvullen na indiening start de proef niet
opnieuw. Een disabled gebruiker kan eigen data lezen en verwijdering aanvragen.
Abonnementsstatus en scannerplanning staan los van elkaar. Zet voor het stoppen
van scans ook **Geplande scans aan** uit in `/beheer/` en controleer eventuele
openstaande verzoeken; een bestaand scanverzoek kan ondanks gepauzeerde planning
nog worden uitgevoerd.

Verwijderverzoeken bekijken:

```sql
select user_id, contact_email, deletion_requested_at from public.profiles
where deletion_requested_at is not null;
```

Handel het verzoek af via Authentication → Users → Delete user. Foreign keys
verwijderen het gekoppelde bedrijfsprofiel en de lijsten mee. Verwijder ook
eventuele handmatige exports en de afzonderlijke scannerinstellingen en
scangegevens. Die zijn niet automatisch gekoppeld aan het klantaccount voor
verwijdering. Handel eerst lopende scans en openstaande scanverzoeken af. De app
registreert alleen het verwijderverzoek en belooft geen onmiddellijke verwijdering.

## Kwaliteitscontroles

```powershell
pnpm typecheck
pnpm lint
pnpm test
pnpm build
pnpm preview
pnpm exec playwright install chromium
pnpm test:e2e
```

Op Windows gebruikt de browserconfig de geïnstalleerde Chrome. Op Linux gebruikt
de browserconfig Playwright Chromium. Vitest test validatie, ID-normalisatie,
export, migraties en PostgreSQL-RLS met twee verschillende gebruikers. De
browsertests onderscheppen Supabase-aanroepen met expliciete fixtures: ze testen
interacties, **niet** de echte Supabase-mailaflevering. De databasebeveiliging
wordt daarnaast onafhankelijk in PostgreSQL getest. Zie `docs/verification.md`
voor de werkelijk uitgevoerde controles en de nog vereiste live acceptatietest.

## Gratis Cloudflare Pages-deployment (zelf uitvoeren)

De app is een echte Next.js App Router static export, geen SSR-site. Auth en
datamutaties gaan rechtstreeks naar Supabase met RLS/RPC-autorisatie. Daardoor
is geen OpenNext/Workers-runtime nodig.

1. Zet alleen dit project in je nieuwe GitHub-repository of kies in Cloudflare
   Pages de projectroot `tender-scanner-web` als je een monorepo houdt.
2. Cloudflare → Workers & Pages → Create → Pages → Git-repository verbinden.
3. Buildcommand: `pnpm install --frozen-lockfile && pnpm build`.
   Outputdirectory: `out`. Node-versie: 22 of nieuwer. Package manager: pnpm
   (volg de vastgelegde `packageManager` in package.json).
4. Voeg de drie publieke environmentvariables uit `.env.example` toe voor de
   build. Ze worden in de statische browserbundle ingebouwd. Gebruik geen
   secret- of service-role sleutel. Een env-wijziging vereist een nieuwe build.
5. Controleer de publieke privacytekst, contactgegevens, grondslag, bewaartermijn
   en verwerkersafspraken vóór echte aanmeldingen. Voeg indien nodig juridische
   bedrijfsgegevens toe; er zijn bewust geen verzonnen gegevens ingevuld.
6. Deploy pas als je dat zelf wilt. Voeg het uiteindelijke HTTPS-domein toe bij
   Supabase Site URL en de expliciete callback-URL's. Controleer SMTP.
7. Test de volledige aanmelding met twee aparte gebruikers en twee browsers.
   Controleer ook de securityheaders uit `public/_headers` op de echte host.

Controleer de actuele limieten en kosten van Cloudflare, Supabase, GitHub Actions,
OpenAI en je SMTP-provider voordat je de capaciteit plant. Ook controles zonder
bedrijfsscan verbruiken GitHub Actions-rekentijd; documenten in artifacts gebruiken
opslag. De limieten in [de architectuurnotities](docs/architecture.md) zijn een
momentopname van het eerdere onderzoek, geen garantie voor de huidige capaciteit.

## Problemen oplossen

- **Accountomgeving niet aangesloten**: controleer `.env.local`, public key en
  project-URL; herstart dev of rebuild Cloudflare.
- **Registreren maar geen mail**: SMTP, toegestane adressen, rate limits en spam
  controleren. Supabase Logs → Auth toont providerproblemen; log geen tokens.
- **Link ongeldig/verlopen**: gebruik dezelfde browser, een nieuwe link en de
  exacte toegestane redirect-URL. Start niet meerdere herstelstromen tegelijk.
- **Profiel laden mislukt**: verifieer e-mail en voer migratie uit vóór registratie.
  Controleer bij een oud testaccount of de registratie-trigger rijen heeft gemaakt.
- **Profiel elders gewijzigd**: herlaad. De database weigert bewust verouderde
  writes zodat een ander tabblad niet wordt overschreven.
- **Opslaan mislukt**: controleer CPV-formaat, dubbele codes/keywords, e-mailadres
  en min/max-bedragen. De transactie rolt bij een fout volledig terug.
- **Uitgeschakeld**: de beheerder moet de status wijzigen; gebruikers kunnen dit
  niet omzeilen door een andere ID in een API-verzoek te zetten.
- **Geen toegang tot Beheer**: controleer of het geverifieerde account in
  `scanner.admins` staat. Gebruik de gebruikers-UUID uit Authentication → Users
  (of `companies.owner_user_id`), niet de bedrijfs-UUID uit `companies.id`.
- **Scan aangevraagd maar nog niet gestart**: wacht op de twee-uurscontrole of
  start Managed Tender Scan handmatig in GitHub. Controleer de repository-variable
  `MANAGED_SCANNER_ENABLED=true` en de laatste plannercontroledatum in de UI.
- **Andere bedrijven starten mee**: een handmatige planneruitvoering verwerkt
  ook andere openstaande verzoeken en bedrijven die volgens hun planning aan de beurt zijn.
- **Build faalt onder een beperkte Windows-sandbox**: voer lokaal `pnpm build`
  uit in een normale terminal. Bij een lokale Turbopack-bug is
  `pnpm exec next build --webpack` een alternatief.

## Bewust buiten scope

Geen betalingen, automatische abonnementsactivering of -beëindiging,
historie-analyse of meerdere medewerkers per klantbedrijf. De browser voert geen
Python-scans uit en beheert geen GitHub-secrets of Environments. Maak die
Environments eenmalig aan in GitHub. Scannerintegratie, AI-beoordeling,
documentverwerking en automatische rapportmails verlopen via de centrale
GitHub-workflow en de gedeelde database. Een lokale codewijziging publiceert
de website niet en voert geen databasemigratie uit; die stappen blijven afzonderlijk.
