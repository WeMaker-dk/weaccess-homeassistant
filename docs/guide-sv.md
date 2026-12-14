# WeAccess i Home Assistant: steg för steg

Med WeAccess-integrationen kan du se och styra dina WeAccess-lås från Home Assistant: lås och lås upp, batteri, gateway, autolås, aktivitet och dörrsensor.

## Det här behöver du

- Home Assistant 2026.3 eller senare
- HACS installerat i Home Assistant (se https://hacs.xyz)
- Ett WeAccess-konto i WeAccess-appen som äger låsen
- Låsen måste ha en gateway för att kunna styras från Home Assistant

## 1. Installera integrationen

1. Öppna **HACS** i Home Assistant.
2. Sök efter **WeAccess**.
   - Hittar du den inte: tryck på de tre prickarna uppe till höger > **Anpassade repositories**. Klistra in `https://github.com/WeMaker-dk/weaccess-homeassistant`, välj typen **Integration** och tryck **Lägg till**.
3. Öppna **WeAccess** och tryck **Ladda ner**.
4. Starta om Home Assistant: **Inställningar > System >** strömikonen **> Starta om Home Assistant**.

## 2. Anslut ditt WeAccess-konto

1. Gå till **Inställningar > Enheter och tjänster > Lägg till integration** och sök efter **WeAccess**.
2. Välj **WeAccess-konto (appen)**.
3. Du skickas till **weaccess.net/connect**. Skriv e-postadressen du använder i WeAccess-appen.
4. Du får en engångskod via e-post. Skriv koden.
5. Se vad Home Assistant får tillgång till och tryck **Tillåt**.
6. Du skickas tillbaka till Home Assistant och dina lås läggs till.

## 3. Använd låsen

Varje lås får en egen enhet med knapparna **Lås** och **Lås upp**, **Batteri**, **Lågt batteri**, **Gateway**, **Autolås**, **Aktivitet** och **Dörr** (Öppen/Stängd) om låset har en dörrsensor.

**Håll olåst** och **Håll olåst till** (standard 16:00): låser upp dörren en gång och håller den olåst till tiden. Autolås är avstängt under tiden. Vid tiden låses dörren och autolås återställs. Tryck **Lås** för att avsluta i förtid. Kan dörren inte låsas får du ett meddelande i Home Assistant. Home Assistant måste vara igång vid tiden för att låsa dörren; tills dess är autolås avstängt.

## 4. Bra att veta

- En upplåsning skickas aldrig två gånger av sig själv. Om vi inte vet om låset öppnades säger Home Assistant det; kontrollera låset innan du försöker igen.
- Status uppdateras ungefär varannan minut.

## 5. Ta bort anslutningen

- I Home Assistant: **Inställningar > Enheter och tjänster > WeAccess >** de tre prickarna **> Ta bort**. Anslutningen tas också bort hos WeAccess.
- Eller på **weaccess.net/connect**: logga in med din e-post och ta bort Home Assistant.
