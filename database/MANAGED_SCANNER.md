# Bedrijven en scans beheren via de website

De nieuwe pagina `/beheer/` beheert de uitvoerbare configuratie in dezelfde
PostgreSQL-database als de scanner. Alleen expliciet aangewezen, geverifieerde
beheerders hebben toegang. Klanten houden hun bestaande zoekprofielpagina.

## Eenmalige activering

1. Zorg dat website en scanner **hetzelfde Supabase-project** gebruiken. De
   bestaande website-migraties en `database/001_scanner.sql` moeten aanwezig zijn.
   Voer `database/002_managed_settings.sql` uit als databasebeheerder in de SQL Editor.
   Voeg de private `scanner`-schema's niet toe aan de exposed API schemas.
2. Wijs je bestaande geverifieerde websiteaccount aan als beheerder, door zijn
   echte UUID uit Authentication → Users in onderstaande query te gebruiken:

   ```sql
   INSERT INTO scanner.admins(user_id) VALUES ('UUID-VAN-JE-ACCOUNT');
   ```

   Dit kan alleen via de databasebeheerder; de browser kan geen beheerrechten toekennen.
3. Importeer de huidige HoB- en Jan Snel-profielen met het meegeleverde
   `database/managed-profile-import.sql`. Je kunt dit bestand opnieuw genereren
   vanuit de actuele profielbestanden, vanuit de repositoryroot:

   ```powershell
   .\.venv\Scripts\python.exe managed_scan.py --seed-sql database/managed-profile-import.sql
   ```

   Op andere systemen: `uv run --locked python managed_scan.py --seed-sql database/managed-profile-import.sql`.
   Voer het gegenereerde bestand uit in de SQL Editor. De import behoudt bestaande
   bedrijfs-ID's en voortgang, overschrijft geen bestaande beheerde instellingen
   en zet **e-mail aanvankelijk uit**. Vul daarna het gewenste ontvangstadres in
   en schakel e-mail per bedrijf expliciet in. Controleer ook de AI-schakelaar:
   de import neemt de actuele profielwaarde over.
4. Publiceer de website met de nieuwe `/beheer/`-route en zet de bijgewerkte
   workflows op de standaardbranch van GitHub. Tot de volgende stap blijven
   bestaande workflows hun profielbestanden gebruiken. UI-wijzigingen zijn dan
   wel opgeslagen, maar worden nog niet door de oude workflows gelezen.
5. Controleer de secrets:
   - Repository-secret `SCANNER_DATABASE_URL` voor het ophalen van de planning.
   - Een GitHub Environment met dezelfde naam als ieder bedrijfs-ID, bijvoorbeeld
     `hob` of `jan-snel`. Bestaande Environment-secrets blijven werken.
   - Per Environment of als repository-fallback: `SCANNER_DATABASE_URL` (hetzelfde
     project), `OPENAI_API_KEY` indien AI aan staat, en de bestaande `SMTP_*`-secrets
     indien mail aan staat. `MAIL_TO` komt bij beheerde scans uit de UI.
   - Geen wachtwoorden of API-sleutels in UI-velden plaatsen.
6. Stel de GitHub repository-variable `MANAGED_SCANNER_ENABLED` in op `true`.
   Deze ene schakelaar activeert **Managed Tender Scan** en slaat de oude HoB-,
   Jan Snel- en generieke handmatige workflow over. Start daarna **Managed Tender
   Scan** eenmaal handmatig en controleer de plannercontroledatum in de UI.

De databasewijzigingen en beheerrechten worden niet automatisch uitgerold door
een websitebuild. Voor lokaal bekijken: `pnpm dev` vanuit `tender-scanner-web`.

## Dagelijks gebruik

- Kies een bedrijf op `/beheer/`, pas de velden aan en klik **Instellingen opslaan**.
  De bedrijfs-ID is na aanmaken vast; de bedrijfsnaam blijft aanpasbaar.
- De planner controleert iedere twee uur. Het gekozen tijdstip is een ondergrens
  in `Europe/Amsterdam`, inclusief zomer-/wintertijd. Een scan kan daardoor tot
  ongeveer twee uur later starten, plus eventuele vertraging bij GitHub.
  Alleen bedrijven die aan de beurt zijn worden als scanjob gestart.
- Interval en eerste scandag bepalen de geplande dagen. Gemiste scandagen worden
  ingehaald zonder het vaste ritme te verschuiven. Vandaag wordt pas vanaf morgen
  opgehaald; er is standaard twee dagen overlap.
- **Scan aanvragen** zet een verzoek klaar voor een volgende planneruitvoering,
  ook als de reguliere planning gepauzeerd is. Er wordt niet direct een GitHub-API
  vanuit de browser aangeroepen. Het verzoek gebruikt de opgeslagen e-mailkeuze.
  Een mislukt verzoek blijft staan; een nieuw verzoek tijdens een scan gaat niet verloren.
- De UI toont de nieuwste uitvoeringsstatus, periode, ophaalvoortgang en een link
  naar de uitvoeringslog met fouten en het downloadartifact. **Status vernieuwen**
  haalt actuele statussen op en bewaart je concept. Om een elders gewijzigde
  configuratie opnieuw te laden, selecteer je het bedrijf opnieuw.
- Elke UI-opslag maakt een revisie en een historische kopie. Gelijktijdig
  bewerken geeft een conflictmelding in plaats van stilzwijgend overschrijven.
- Een wijziging aan selectie/prompt of eerste publicatiedatum laat de scanner
  opnieuw vanaf de ingestelde eerste datum ophalen bij de volgende scandag.
  Dit kan nieuwe AI-kosten en nieuwe GO-mails voor opnieuw beoordeelde versies geven.
- De klantimport neemt een **kopie** van een afgerond websiteprofiel over,
  inclusief uitgeklapte CPV-subcategorieën, frequentie en ontvanger. Je controleert
  de gegenereerde criteria en publiceert ze met **Instellingen opslaan**.
  Latere klantwijzigingen worden pas actief na opnieuw overnemen en opslaan.
  Abonnementsstatus en proefperiode activeren geen scans automatisch.
- Nieuwe bedrijven beginnen met planning en mail uit. Maak het bijbehorende
  Environment aan en controleer de secrets voordat je planning/AI/mail aanzet.

## Handmatig starten vanuit GitHub

Met **Scan aanvragen** zet je in de beheeromgeving een verzoek klaar voor het
geselecteerde bedrijf. Je kunt op de volgende twee-uurscontrole wachten of de
planner direct laten kijken:

1. Open je repository in GitHub en ga naar **Actions → Managed Tender Scan**.
2. Klik op **Run workflow**, selecteer de standaardbranch (hier `main`) en
   bevestig met **Run workflow**.
3. Open de uitvoering om de voortgang te volgen. Klik na afloop in de
   beheeromgeving op **Status vernieuwen**.

Deze handmatige start controleert **alle bedrijven in de beheeromgeving**, maar
forceert geen scan voor ieder bedrijf. Er starten alleen scans voor bedrijven
met een openstaand scanverzoek, of met een ingeschakelde planning waarvan het
ingestelde tijdstip is bereikt en de geplande scan nog niet succesvol is afgerond.
Andere bedrijven die aan de beurt zijn kunnen dus tegelijk met jouw aangevraagde
scan worden uitgevoerd. Een openstaand verzoek mag ook bij gepauzeerde planning
worden uitgevoerd en gebruikt de opgeslagen AI- en e-mailinstellingen.

`MANAGED_SCANNER_ENABLED` moet hiervoor op `true` staan. De oude workflows
**Jan Snel Tender Scan**, **Weekly Tender Scan** en **Company Tender Scan** slaan
hun scan dan over, ook bij handmatig starten. **Scanner Tests** kan bij
codewijzigingen blijven draaien; die workflow scant geen echte aanbestedingen en
verstuurt geen aanbestedingsmails. De lokale website en je computer hoeven voor
de GitHub-scans niet aan te blijven.

## Nieuw bedrijf toevoegen

1. Laat de klant registreren, het e-mailadres bevestigen en het zoekprofiel afronden.
2. Open als beheerder **Bedrijf toevoegen → Klantprofiel overnemen →
   Klantprofielen ophalen**. Selecteer de klant en neem het profiel over in concept.
3. Kies vóór de eerste opslag een vaste bedrijfs-ID, bijvoorbeeld `voorbeeld-bv`.
   Controleer planning, eerste publicatiedatum, CPV-codes, zoekwoorden,
   beoordelingscriteria en ontvanger. Sla de instellingen op.
4. Maak in GitHub onder **Settings → Environments** een Environment met exact
   dezelfde naam als de bedrijfs-ID. De bestaande repository-secrets kunnen
   worden gebruikt als het bedrijf dezelfde database-, AI- en SMTP-voorzieningen gebruikt.
5. Vraag een testscan aan. Voor direct ophalen moet de eerste publicatiedatum
   uiterlijk gisteren zijn. Controleer de uitvoering en test daarna de mailkeuze.
6. Schakel de gewenste automatische planning en e-mailverzending in en sla op.

Voor een nieuw bedrijf zijn geen extra workflowbestanden of codewijzigingen nodig.
Latere klantwijzigingen neem je opnieuw over en sla je op; ze veranderen de
scannerconfiguratie niet automatisch.

## E-mail met en zonder AI

Met AI aan blijft de bestaande `GO-aanbestedingen.html`-samenvatting gelden:
alleen nieuwe GO-beoordelingen worden meegestuurd. Met AI uit bevat de mail
`Aanbestedingen-door-filters.html`: nieuwe publicaties die zowel de CPV- als de
zoekwoordfilter passeren, met opdrachtgever, publicatiedatum, beschikbare deadline,
passende CPV-codes, gevonden zoekwoorden en een TenderNed-link. Deze krijgen
expliciet het label **Niet door AI beoordeeld**, zonder GO-oordeel. Een herkende
leidraad is voor dit filteroverzicht niet vereist. Technische fouten blijven in
de databasevariant wachten op herverwerking.

Beide soorten resultaten gebruiken de bestaande mailwachtrij, deduplicatie en
herhaalpogingen. Bij nul nieuwe resultaten wordt een melding zonder HTML-bijlage
verstuurd. Deze uitbreiding vereist geen nieuwe databasemigratie. Bij de eerste
scan zonder AI na deze update worden eerdere publicaties vanaf de ingestelde
eerste publicatiedatum opnieuw verwerkt om ook eerder overgeslagen filtermatches
te kunnen vastleggen. De AI-route behoudt zijn bestaande selectieversie.

## Terugschakelen

Pauzeer zo nodig de lopende managed workflow. Zet `MANAGED_SCANNER_ENABLED` op
`false` om de oorspronkelijke workflows weer te gebruiken. Zij lezen dan weer
de profielbestanden in Git, niet de UI-instellingen. Databasevoortgang blijft
behouden; wisselende selecties kunnen wel een herbeoordeling veroorzaken.
Verwijder de nieuwe tabellen niet om tijdelijk terug te schakelen.
