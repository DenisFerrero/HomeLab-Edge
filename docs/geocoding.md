# Ricerca dei luoghi (Photon)

[Photon](https://github.com/komoot/photon) cerca luoghi e indirizzi su OpenStreetMap. homelab-edge ne avvia uno solo,
comune ai servizi del server:

- **Travel Planner**: ricerca dei luoghi, "Cosa c'è qui vicino", importazione dei luoghi senza coordinate;
- **car-tracking**: indirizzi delle posizioni (viaggi, posizione dal vivo, notifiche, widget).

È **facoltativo**, per tenere leggere le installazioni con le sole funzioni essenziali: spento finché
`COMPOSE_PROFILES` non contiene `geocoding`. Senza, ogni servizio ne fa a meno da sé: Travel Planner usa l'istanza
pubblica `photon.komoot.io`, car-tracking mostra le coordinate (le posizioni delle auto non vanno a servizi
pubblici).

I servizi lo raggiungono dalla rete `edge` con il nome `homelab-photon`, porta 2322: nessuna etichetta di Traefik,
da Internet non si vede.

## Attivarlo

Nel `.env` di homelab-edge:

```bash
COMPOSE_PROFILES=geocoding          # con la copia fuori dal server: offsite,geocoding
GEOCODING_DUMP_URL=https://download1.graphhopper.com/public/europe/italy/photon-dump-italy-1.0-latest.jsonl.zst
GEOCODING_COUNTRIES=it,sm,va
```

Poi, dalla cartella di homelab-edge:

```bash
geocoding/geocoding.sh import       # costruisce l'immagine, scarica il dump, lo importa e avvia Photon
docker compose up -d                # le volte successive basta questo
```

e nei servizi `GEOCODING_URL=http://homelab-photon:2322` (`.env.production` di Travel Planner, `.env` di
car-tracking), quindi il loro riavvio.

I dati sono i dump per paese di [GraphHopper](https://download1.graphhopper.com/public/), aggiornati ogni settimana:
l'Italia pesa circa 600 MB compressi. Lo script scarica il dump (solo se è cambiato), lo importa con le lingue
italiana, inglese e spagnola e sostituisce il database: durante l'importazione, che per l'Italia richiede qualche
decina di minuti, Photon continua a rispondere con i dati precedenti. Per tenerli aggiornati basta rilanciarlo,
anche da cron una volta a settimana.

- **Risorse**: per l'Italia ~3 GB di disco (`geocoding/data`) e `GEOCODING_MEMORY=3g` (limite del container; Java
  ne usa il 65%, il resto serve all'indice). Misurato: importazione in ~10 minuti con un picco di 2,5 GB; in servizio
  ~1 GB più la cache dell'indice, che il sistema libera quando serve.
- **Più paesi**: Photon importa un dump alla volta: per paesi diversi serve un dump che li contenga tutti (es. quello
  di un continente) e i loro codici in `GEOCODING_COUNTRIES`.
- **Lingue**: italiano, inglese e spagnolo (quelle delle app). Un servizio che chiede un'altra lingua riceve un errore
  e riprova senza: nomi locali.
- **Monitoraggio**: il container ha un healthcheck; non sano, lo segnala il [monitoraggio](monitoraggio.md).

## Versione

L'immagine si costruisce sul server (`geocoding/Dockerfile`, non c'è un'immagine ufficiale di Photon) e porta la
versione nel nome (`homelab-photon:<PHOTON_VERSION>`): Watchtower non la aggiorna. Per cambiare versione:
`PHOTON_VERSION` nel `.env`, poi `geocoding/geocoding.sh import`, che reimporta i dati con la nuova versione.
Dependabot segnala solo l'immagine di base di Java.

## Da Travel Planner

Prima Photon era di Travel Planner (profilo `geocoding` del suo compose). I dati sono gli stessi, con la stessa
versione: per non reimportarli, a Travel Planner fermo,

```bash
mv /srv/Travel-planner/infra/data/photon/current /srv/homelab-edge/geocoding/data/current
```

(e, se c'è, la cartella `dumps` accanto), poi `docker compose up -d` qui e `GEOCODING_URL=http://homelab-photon:2322`
in Travel Planner.

## Sviluppo

`docker-compose.dev.yml` include una variante con la porta su `127.0.0.1:2322`: le API avviate sul PC lo
raggiungono su `http://localhost:2322`. Un paese piccolo basta (Andorra: meno di 1 MB), es. nel `.env`

```bash
GEOCODING_DUMP_URL=https://download1.graphhopper.com/public/europe/andorra/photon-dump-andorra-1.0-latest.jsonl.zst
GEOCODING_COUNTRIES=ad
```

poi `geocoding/geocoding.sh import --dev`.
