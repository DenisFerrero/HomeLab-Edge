# Passkey

Per entrare nei servizi servono **due verifiche**: la password e una passkey (impronta, volto o PIN del telefono o
del computer, oppure una chiave di sicurezza) o, in alternativa, un [codice a tempo](#codici-a-tempo) da un'app.
Authelia le chiede insieme (`policy = "two_factor"`, predefinita); un servizio dichiarato con `policy = "one_factor"`
chiede solo la password.

Il comportamento descritto qui è stato provato con Authelia 4.39.28 (registrazione, accesso con passkey e password,
utente senza gruppo).

## Primo accesso: registrare la passkey

1. Il servizio rimanda alla pagina di accesso: nome utente e password.
2. Authelia chiede il secondo fattore e, non essendoci ancora passkey, propone **Registra dispositivo**.
3. **Aggiungi**: Authelia manda per email un **codice monouso** e lo chiede nella finestra (serve a dimostrare che
   chi registra la passkey è il titolare dell'account, non solo chi conosce la password).
4. Dopo il codice: un nome per la passkey (es. "Telefono"), poi il telefono o il computer la crea.
5. La passkey appena creata fa da secondo fattore e si torna al servizio.

Si possono registrare più passkey (telefono, computer, chiave di sicurezza) dalla pagina delle impostazioni di
Authelia (`https://AUTH_HOST/settings`), sempre con il codice via email.

## Accessi successivi

Due modi, entrambi con due verifiche:

- **Accedi con una passkey** (pulsante della pagina di accesso): la passkey sceglie l'utente senza scrivere il nome;
  subito dopo Authelia chiede la **password** ("Inserisci la password per confermare la tua identità"). Il
  servizio riceve un accesso a due fattori (`amr` contiene `mfa`).
- Nome utente e password, poi la passkey come secondo fattore.

Con "Ricordami" la sessione di Authelia dura un mese; altrimenti un giorno (12 ore di inattività). Una sessione
valida vale per tutti i servizi sotto `BASE_DOMAIN`.

## Problemi frequenti

- **"Rate Limit Exceeded" o la finestra del codice non compare**: troppe richieste del codice in poco tempo
  (limite di Authelia sulla richiesta di verifica). Aspettare qualche minuto e riprovare.
- **Codice non arrivato**: controllare le impostazioni `SMTP_*` e `docker compose logs authelia`.
- **Telefono perso**: entrare con un'altra passkey e cancellare quella persa nelle impostazioni. Se non ce ne sono
  altre, un amministratore le cancella tutte:

    ```bash
    docker compose exec authelia authelia storage user webauthn delete <utente> --all --config /config/configuration.yml
    ```

    Al prossimo accesso l'utente ne registra una nuova con il codice via email.
- **Passkey non riconosciuta dopo un cambio di dominio**: le passkey sono legate al dominio della pagina di accesso
  (`AUTH_HOST`/`BASE_DOMAIN`); cambiandolo vanno registrate di nuovo.
- WebAuthn non funziona su un indirizzo IP: in sviluppo le passkey si provano su `https://auth.edge.localhost:9091`
  ([Sviluppo](sviluppo.md)).

## Codici a tempo

In alternativa alla passkey, il secondo fattore può essere un **codice a tempo** (TOTP) di un'app di autenticazione:
Aegis (Android, consigliata: libera, con backup cifrato), 2FAS, Google Authenticator, o il gestore di password se li
genera. Serve per chi non ha un telefono o un computer con le passkey, o come riserva se si perde il telefono.

- Si registra come la passkey: alla prima richiesta del secondo fattore **Altri metodi** → **Codice monouso**, oppure
  da `https://AUTH_HOST/settings`; prima Authelia manda il codice per email, poi mostra il QR da inquadrare con
  l'app.
- Agli accessi Authelia propone il metodo usato l'ultima volta; **Altri metodi** passa all'altro.
- Il codice cambia ogni 30 secondi: l'ora del telefono deve essere giusta (automatica).
- Una passkey resta più sicura: non si può farsi rubare con una pagina falsa, un codice sì (lo si scrive a mano).
  Chi ha entrambi usi la passkey e tenga il codice come riserva.
- Telefono perso: un amministratore cancella il codice con
  `docker compose exec authelia authelia storage user totp delete <utente> --config /config/configuration.yml`.

Attivi in modo predefinito (`TOTP_ENABLED=true`); con `TOTP_ENABLED=false` restano solo le passkey.
