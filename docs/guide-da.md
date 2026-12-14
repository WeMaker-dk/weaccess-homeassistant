# WeAccess i Home Assistant: trin for trin

Med WeAccess-integrationen kan du se og styre dine WeAccess-låse fra Home Assistant: lås og lås op, batteri, gateway, auto-lås, aktivitet og dørsensor.

## Det skal du bruge

- Home Assistant 2026.3 eller nyere
- HACS installeret i Home Assistant (se https://hacs.xyz)
- En WeAccess-konto i WeAccess-appen, som ejer låsene
- Låsene skal have en gateway for at kunne styres fra Home Assistant

## 1. Installér integrationen

1. Åbn **HACS** i Home Assistant.
2. Søg efter **WeAccess**.
   - Kan du ikke finde den, så tryk på de tre prikker øverst til højre > **Brugerdefinerede repositories**. Indsæt `https://github.com/WeMaker-dk/weaccess-homeassistant`, vælg typen **Integration**, og tryk **Tilføj**.
3. Åbn **WeAccess**, og tryk **Download**.
4. Genstart Home Assistant: **Indstillinger > System >** tænd/sluk-ikonet **> Genstart Home Assistant**.

## 2. Forbind din WeAccess-konto

1. Gå til **Indstillinger > Enheder og tjenester > Tilføj integration**, og søg efter **WeAccess**.
2. Vælg **WeAccess-konto (appen)**.
3. Du sendes til **weaccess.net/connect**. Skriv den e-mail, du bruger i WeAccess-appen.
4. Du får en engangskode på e-mail. Skriv koden.
5. Se, hvad Home Assistant får adgang til, og tryk **Tillad**.
6. Du sendes tilbage til Home Assistant, og dine låse bliver tilføjet.

Bruger du Home Assistant uden for dit hjemmenetværk eller får du en fejl om adressen, så tjek at **Indstillinger > System > Netværk** har den rigtige adresse til din Home Assistant.

## 3. Brug låsene

Hver lås får sin egen enhed med:

- Knapperne **Lås** og **Lås op**. Mens WeAccess taler med låsen, står der "Låser op...".
- **Hold ulåst** og **Hold ulåst til** (standard 16:00): låser døren op én gang og holder den ulåst til tidspunktet. Auto-lås er slået fra imens. På tidspunktet låses døren, og auto-lås sættes tilbage. Tryk **Lås** for at stoppe før tid. Kan døren ikke låses, får du en besked i Home Assistant. Home Assistant skal køre på tidspunktet for at låse døren; indtil da er auto-lås slået fra.
- **Batteri**, **Lavt batteri** og **Gateway** (forbindelse).
- **Auto-lås** (sekunder).
- **Aktivitet**: låst op, låst, mislykkede forsøg og dør åbnet/lukket.
- **Dør** (Åben/Lukket), hvis låsen har en dørsensor. Den dukker op første gang døren åbnes.

Ønsker du, at oplåsning kræver en kode i Home Assistant, så gå til **Indstillinger > Enheder og tjenester > WeAccess > Konfigurer**.

Færdige automationer ligger under **Blueprints** (Indstillinger > Automatiseringer og scener) (fx besked ved oplåsning og besked ved lavt batteri). Filerne ligger i `blueprints/automation/weaccess` og `blueprints/script/weaccess`. Retter du i en af dem, bliver den ikke overskrevet; de andre opdateres med integrationen.

## 4. Godt at vide

- En oplåsning sendes aldrig to gange af sig selv. Ved vi ikke, om låsen åbnede, siger Home Assistant det, og du bør tjekke låsen, før du prøver igen.
- Status opdateres cirka hvert andet minut. Dør åbnet/lukket kommer, når gatewayen sender det op, typisk inden for sekunder til et par minutter.

## 5. Fjern forbindelsen

- I Home Assistant: **Indstillinger > Enheder og tjenester > WeAccess >** de tre prikker **> Slet**. Forbindelsen fjernes også hos WeAccess.
- Eller på **weaccess.net/connect**: log ind med din e-mail, og fjern Home Assistant under dine forbindelser.

## Erhverv og partnere

Har du fået steds-ID, partnernøgle og API-nøgle fra WeAccess, så vælg **Erhverv / partner** i trin 2 i stedet. Her får du også gæsteadgange, passageskema og kalender.
