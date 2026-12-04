# Disco cifrato

Facoltativo, da decidere **prima di installare il sistema**: il disco cifrato con LUKS si sceglie durante
l'installazione di Debian o Ubuntu, non si aggiunge bene dopo. All'avvio il disco si sblocca da solo solo se il
server è **nella rete di casa** (lo conferma un piccolo server **Tang** su un altro dispositivo) **e** sul suo
hardware (il **TPM** della scheda madre). Altrimenti chiede la passphrase.

## Contro cosa protegge

Serve quando qualcuno ha in mano il disco o il server spento: furto in casa, disco guasto mandato in garanzia, disco
vecchio buttato o venduto. Senza cifratura si leggono tutti i dati dei servizi (foto, posizioni, email, spese) e i
segreti: chiavi dei servizi, chiave del database di Authelia e la **password della copia fuori dal server**, con cui
si leggono anche i backup in un altro posto.

| Caso | Senza cifratura | Con TPM + Tang |
|---|---|---|
| Disco tolto dal server (garanzia, buttato, rubato da solo) | tutto leggibile | illeggibile: manca il TPM |
| Server rubato intero e acceso altrove | tutto leggibile | chiede la passphrase: manca Tang |
| Server e dispositivo con Tang rubati insieme | tutto leggibile | si può sbloccare rimettendo Tang allo stesso indirizzo: tenerlo in un'altra stanza, non accanto al server |
| Server acceso attaccato dalla rete (servizio bucato, ransomware) | non cambia | non cambia: il disco è già sbloccato. Lì servono firewall, CrowdSec, container irrobustiti e la [copia non cancellabile](backup-offsite.md#copia-non-cancellabile-dal-server) |

Il riavvio automatico dopo gli aggiornamenti (06:30, [Preparazione del server](server.md#sistema-e-aggiornamenti-automatici))
e la ripartenza dopo un blackout restano senza nessuno davanti: TPM e Tang rispondono da soli.

## Cosa serve

- **TPM 2.0** attivo nel BIOS/UEFI (a volte si chiama fTPM o PTT) e **Secure Boot** attivo; controllo da un sistema
  avviato: `ls /dev/tpmrm0` e `mokutil --sb-state` ("SecureBoot enabled"). Senza TPM vedi
  [Senza TPM](#senza-tpm).
- **Un secondo dispositivo sempre acceso** nella rete di casa per Tang: un Raspberry Pi, un NAS con Docker, un vecchio
  mini PC. Tang usa pochissime risorse e non contiene dati; ha un indirizzo fisso (prenotazione DHCP sul router).
- **Una passphrase lunga** (es. 6-7 parole a caso), salvata nel password manager insieme alla password della
  [copia fuori dal server](backup-offsite.md): è l'unico modo per entrare se TPM o Tang non rispondono. Mai salvata
  sul server.

## 1. Installazione del sistema con il disco cifrato

Nell'installazione del sistema, al partizionamento:

- **Debian 13**: "Guidato - usa l'intero disco e imposta LVM cifrato".
- **Ubuntu Server 24.04**: "Use an entire disk", con "Set up this disk as an LVM group" e "Encrypt the LVM group with
  LUKS".

Viene cifrato tutto tranne le piccole partizioni di avvio (EFI e `/boot`): sistema, swap, `/srv` con homelab-edge e
i servizi, i dati di Docker. La passphrase chiesta qui è quella di riserva. Poi si prosegue con la
[Preparazione del server](server.md) come al solito: per ora il server chiede la passphrase a ogni avvio.

**Altri dischi** (es. un disco a parte per le foto di Immich): si cifrano anche loro con LUKS e si sbloccano con un
file chiave che sta sul disco di sistema, già cifrato, così si aprono da soli dopo di lui:

```bash
sudo cryptsetup luksFormat /dev/sdX                      # cancella il disco; chiede una passphrase di riserva
sudo install -d -m 700 /etc/cryptsetup-keys.d
sudo dd if=/dev/urandom of=/etc/cryptsetup-keys.d/dati.key bs=64 count=1
sudo chmod 600 /etc/cryptsetup-keys.d/dati.key
sudo cryptsetup luksAddKey /dev/sdX /etc/cryptsetup-keys.d/dati.key
echo "dati UUID=$(sudo blkid -s UUID -o value /dev/sdX) /etc/cryptsetup-keys.d/dati.key luks" | sudo tee -a /etc/crypttab
sudo cryptsetup open /dev/sdX dati --key-file /etc/cryptsetup-keys.d/dati.key
sudo mkfs.ext4 /dev/mapper/dati                          # poi in /etc/fstab come /dev/mapper/dati
```

## 2. Tang sul secondo dispositivo

Debian, Raspberry Pi OS o Ubuntu:

```bash
sudo apt install tang
sudo systemctl edit tangd.socket
```

Nell'editor, per spostarlo dalla porta 80 a una porta sua:

```ini
[Socket]
ListenStream=
ListenStream=7500
```

```bash
sudo systemctl enable --now tangd.socket
curl -s http://localhost:7500/adv | head -c 80; echo    # risponde con un JSON: le chiavi sono state create
sudo tang-show-keys 7500                                # impronta della chiave, serve al passo 3
```

La porta di Tang si apre solo al server (con ufw sul dispositivo: `sudo ufw allow from <indirizzo del server> to any
port 7500 proto tcp`), e sul router non si inoltra: da Internet Tang non deve rispondere, altrimenti un server rubato
lo raggiungerebbe da fuori.

Le chiavi di Tang (`/var/lib/tang`) **non vanno nei backup** del server né nella copia fuori casa: insieme al disco
basterebbero a sbloccarlo. Se il dispositivo si rompe, si sblocca con la passphrase e si ripete il passo 3 con un Tang
nuovo.

## 3. Sblocco automatico sul server

```bash
sudo apt install clevis clevis-luks clevis-tpm2 clevis-initramfs
sudo blkid -t TYPE=crypto_LUKS -o device                 # la partizione cifrata, es. /dev/nvme0n1p3
```

Collegamento con tutte e due le condizioni (`"t":2`: servono TPM **e** Tang); `<tang>` è l'indirizzo fisso del
dispositivo:

```bash
sudo clevis luks bind -d /dev/nvme0n1p3 sss \
  '{"t":2,"pins":{"tpm2":{"pcr_bank":"sha256","pcr_ids":"7"},"tang":[{"url":"http://<tang>:7500"}]}}'
```

Chiede la passphrase del disco e se fidarsi della chiave di Tang: l'impronta mostrata deve essere quella di
`tang-show-keys` del passo 2. PCR 7 lega lo sblocco allo stato di Secure Boot: gli aggiornamenti del kernel non lo
cambiano.

All'avvio il sistema deve raggiungere Tang prima di montare il disco, quindi la rete va accesa già nell'initramfs.
In `/etc/default/grub`, aggiungere `ip=dhcp` a `GRUB_CMDLINE_LINUX` (es. `GRUB_CMDLINE_LINUX="ip=dhcp"`), poi:

```bash
sudo update-grub
sudo update-initramfs -u -k all
sudo clevis luks list -d /dev/nvme0n1p3                  # una riga sss con tpm2 e tang
```

## 4. Prove

Prima di fidarsi, da davanti al server (con tastiera e schermo):

1. **Riavvio normale**: `sudo reboot`. Atteso: nessuna richiesta di passphrase, servizi su da soli.
2. **Senza Tang**: sul dispositivo `sudo systemctl stop tangd.socket`, poi riavviare il server. Atteso: dopo qualche
   secondo chiede la passphrase (come lontano da casa); scriverla per entrare. Riaccendere Tang con
   `sudo systemctl start tangd.socket`.
3. **Passphrase di riserva**: scriverla almeno una volta dal password manager (prova 2), per essere sicuri che sia
   quella giusta.

Se la prova 1 chiede la passphrase: di solito la rete dell'initramfs non è partita (manca il driver della scheda di
rete o `ip=dhcp`) oppure Tang non risponde dal server (`curl http://<tang>:7500/adv`).

## Quando chiede la passphrase

- **Tang spento o irraggiungibile** (dispositivo rotto, rete di casa giù): passphrase, poi si sistema Tang. Con un
  Tang nuovo:
  `sudo clevis luks unbind -d /dev/nvme0n1p3 -s <slot>` (lo slot è nella riga di `clevis luks list`) e di nuovo il
  `bind` del passo 3.
- **Aggiornamento del BIOS/UEFI o di Secure Boot** (cambia PCR 7): passphrase, poi
  `sudo clevis luks regen -d /dev/nvme0n1p3 -s <slot>`.
- **Server rubato o disco in un altro computer**: è il caso per cui c'è tutto questo.

Mentre il server aspetta la passphrase non gira niente, nemmeno il [monitoraggio](monitoraggio.md#controllo-da-fuori):
lo nota solo un controllo da un'altra rete.

### Sbloccare da remoto

Facoltativo: per scrivere la passphrase via SSH dalla rete di casa o dalla VPN invece che con la tastiera, un piccolo
server SSH nell'initramfs.

```bash
sudo apt install dropbear-initramfs
sudo cp ~/.ssh/authorized_keys /etc/dropbear/initramfs/authorized_keys
echo 'DROPBEAR_OPTIONS="-p 2222 -s -j -k"' | sudo tee -a /etc/dropbear/initramfs/dropbear.conf
sudo update-initramfs -u -k all
```

Quando il server aspetta: `ssh -p 2222 root@<server>` e `cryptroot-unlock`. La porta 2222 come la 22: nessun inoltro
sul router.

## Senza TPM

Solo con Tang (`"t":1`, o direttamente il pin `tang`):

```bash
sudo clevis luks bind -d /dev/nvme0n1p3 tang '{"url":"http://<tang>:7500"}'
```

Protegge ancora dal furto del server intero e lontano da casa, ma un disco tolto e collegato a un computer nella rete
di casa (dove Tang risponde) si sblocca.

## Server già installato senza cifratura

Il disco di sistema non si converte sul posto in modo affidabile: si reinstalla e si riparte dai backup. È la stessa
cosa della prova di ripristino della [Preparazione del server](server.md#in-ordine) (punto 9), quindi conviene
farle insieme:

1. Backup freschi di tutto ([Backup e ripristino](backup-ripristino.md), [Backup dei database](backup-database.md),
   quelli dei servizi) e una copia fuori dal server riuscita dopo (`offsite.py`), con la sua password a portata.
2. Reinstallazione con il disco cifrato ([passo 1](#1-installazione-del-sistema-con-il-disco-cifrato)), poi
   [Preparazione del server](server.md) e [Installazione](installazione.md).
3. Ripristino dai backup, passi 2-4 di questa pagina, [controllo finale](server.md#controllo-finale).
4. Il vecchio disco, se si tiene o si cambia, va cancellato (`blkdiscard` per gli SSD, `shred` per i dischi
   meccanici) prima di uscire di casa.
