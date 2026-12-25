# Smart Friends Box: Endlagen ohne die Original-App einstellen

Die Smart-Friends-App ist aus den App-Stores verschwunden. Die Smart Friends Box funktioniert aber lokal weiter,
und alle Einrichtungs-Assistenten laufen **in der Box selbst** – die App hat nur deren Dialoge angezeigt.

Dieses kleine Werkzeug macht genau das: Es meldet sich lokal an der Box an, startet einen Assistenten
(z. B. **"Drehrichtung und Endlagen justieren"** fuer Schellenberg-Funk-Rohrmotoren) und zeigt dessen Dialoge im Browser an.
Kein Cloud-Zugang, keine Abhaengigkeiten ausser Python.

*English summary below.*

## Was es kann

- **Endlagen neu setzen** fuer Schellenberg "Rohrmotor PREMIUM" (`SchellenbergRadioMotor_V2`): Drehrichtung pruefen und Endlagen setzen. Die einzelnen Schritte gibt die Box vor.
- **Handsender nachtraeglich hinzufuegen** (Aktion der Box, hier nur durchgereicht).
- Status je Rollladen: Stoerung (z. B. "Endlagen unbekannt"), Position, Funkqualitaet; normales Auf/Stopp/Ab.
- Kommandozeile zum Auslesen der Box und zum Senden beliebiger Protokoll-Nachrichten.

Getestet mit einer Smart Friends Box (Firmware 4.4.1) und einem Rohrmotor PREMIUM V2. Andere Geraete und Aktionen
sollten funktionieren, weil die Dialoge generisch dargestellt werden, sind aber ungetestet.

## Voraussetzungen

- Python 3.10 oder neuer, keine weiteren Pakete
- Box und PC im selben Netz, IP-Adresse der Box
- Benutzername und Passwort eines Box-Benutzers mit Administratorrechten (die aus der App)

## Benutzung

```
python sf.py setup              einmalig: IP, Benutzername, Passwort abfragen
python endlagen_app.py          App starten, der Link steht im Fenster
python endlagen_app.py --lan    zusaetzlich vom Handy im Heimnetz erreichbar
```

1. Link im Browser oeffnen (mit `--lan` am besten auf dem Handy, damit du am Rollladen stehen kannst).
2. Rollladen auswaehlen.
3. "Drehrichtung und Endlagen justieren" zweimal antippen (der zweite Tipp bestaetigt).
4. Den Dialogen der Box folgen.

`sf.py setup` speichert in `config.json` nur einen Hash des Passworts, nicht das Passwort selbst.
Der Hash reicht aber zum Anmelden an der Box – die Datei also nicht weitergeben.

## Sicherheitshinweise

- **Bleib am Rollladen.** Ohne Endlagen kennt der Motor keine Grenzen. "Stopp" unter "Normal fahren" haelt ihn an.
- Der Link enthaelt einen Zugangsschluessel. Mit `--lan` kann jeder im Heimnetz, der den Link kennt, die Rolllaeden bedienen.
  Die App nach der Einrichtung mit Strg+C beenden.
- "Zuruecksetzen und Loeschen" ist absichtlich nicht eingebaut.
- Inoffizielles Werkzeug, Benutzung auf eigene Gefahr. Keine Verbindung zu Smart Friends, Schellenberg oder dem Hersteller der Box-Software.

## Weitere Kommandos

```
python sf.py dump           komplette Konfiguration der Box nach dump.json (enthaelt persoenliche Daten!)
python sf.py list [filter]  Geraete aus dump.json auflisten
python sf.py set <id> <wert>
python sf.py raw '<json>'   beliebige Nachricht senden und Antworten anzeigen
python sf.py watch [sek]    Push-Meldungen der Box mitlesen
```

## Protokoll

Das lokale Protokoll (TLS auf Port 4300, JSON-Zeilen) ist in [PROTOCOL.md](PROTOCOL.md) beschrieben, inklusive:

- Start einer Geraete-Aktion: `executeDeviceCommand` mit `deviceID` und `deviceCommand`
- Format der gefuehrten Ablaeufe (`programmingProcess`) und der Antworten darauf
- Liste der wichtigsten Kommandos und bekannte Stolperfallen

## Danke

Login und Grundkommandos stammen aus der Vorarbeit von
[LoPablo/smartFriendsApi](https://github.com/LoPablo/smartFriendsApi),
[GimpArm/smartfriends-bridge](https://github.com/GimpArm/smartfriends-bridge),
[Black-Thunder/ioBroker.smartfriends](https://github.com/Black-Thunder/ioBroker.smartfriends) und
[devwbb/RolloFriends](https://github.com/devwbb/RolloFriends).

## Lizenz und Herkunft

MIT-Lizenz, siehe [LICENSE](LICENSE). Der Code in diesem Repository ist neu geschrieben. Es enthaelt keinen Code,
keine Bilder und keine Zertifikate aus der Original-App oder der Box-Firmware; beschrieben wird nur die Schnittstelle,
soweit sie noetig ist, um die eigene Box weiter zu benutzen.

---

## English summary

The Smart Friends app is no longer available, but the Smart Friends Box (Schellenberg, ABUS, Steinel, Paulmann) keeps working
locally, and all setup wizards run **inside the box** – the app only rendered their dialogs.

This tool logs in to the box over the local protocol (TLS on port 4300, JSON lines), starts a device action such as
*"adjust rotation direction and end positions"* for Schellenberg radio tube motors, and renders the box's dialogs in a browser.
Python 3.10+, no dependencies.

```
python sf.py setup              once: box IP, user name, password (only a hash is stored)
python endlagen_app.py [--lan]  start the app; open the printed link
```

The two pieces missing from earlier open-source work are documented in [PROTOCOL.md](PROTOCOL.md) (German):
`executeDeviceCommand(deviceID, deviceCommand)` starts an action from a device's `actionCommands`, and wizard steps
(`responseCode 6`, `programmingProcess`) are answered with a message that has **no** `command` key –
`{"target": <target>, "<nextCommand>": {"items": [<pressed item and input items>]}}`.

Unofficial, use at your own risk. Stay next to the shutter while setting end positions.
