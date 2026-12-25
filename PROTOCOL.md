# Smart Friends Box – Protokoll

Lokales Protokoll zwischen der Smart-Friends-App und der Smart Friends Box
(getestet mit Firmware `shsVersion 4.4.1`, API-Version 3.4). Quellen: die unten genannten Open-Source-Projekte
fuer den Login, der JavaScript-Code der Original-App (SmartFriends 3.6.4) fuer alles Weitere, und Tests an einer echten Box.

## Verbindung

- TCP-Port **4300**, TLS 1.2, Zertifikat der Box von einer herstellereigenen CA (`CN=homeserver`).
- Eine JSON-Nachricht pro Zeile. Der Client schliesst mit `\n` ab, die Box mit `\r\n`.
- Keine Request-IDs. Nach dem Login haengt der Client `"sessionID"` an jede Nachricht.
- Unbekannte Kommandos beantwortet die Box gar nicht.

## Anmeldung

```
>> {"command":"helo","username":"<name>"}
<< {"response":{"majorApiVersion":"3","salt":"<b64>","sessionSalt":"<b64>"},"responseCode":1}

h1     = base64( SHA256( utf8(passwort) + b64decode(salt) ) )
digest = base64( SHA1  ( utf8(h1)       + b64decode(sessionSalt) ) )

>> {"command":"login","username":"<name>","digest":"<digest>",
    "cSymbol":"D19033i","shcVersion":"3.6.4","shApiVersion":"3.4"}
<< {"response":{"sessionID":"...","hardware":"SmartFriendsBox","shsVersion":"4.4.1-release",...},"responseCode":1}
```

`shApiVersion` sollte zur Box passen (hier 3.4). Die Original-App sendet fuer `majorApiVersion` 2 den Wert `2.20` und fuer 3 den Wert `3.3`.
Zu klein: die Box meldet nach `getAllNewInfos` "App aktualisieren" (harmlos). Zu gross: die Box bietet ein Firmware-Update an.

## Antwort-Codes (`responseCode`)

| Code | Bedeutung |
| ---- | --------- |
| 1    | Antwort auf ein Kommando |
| 2    | Push: `newDeviceValue`, `newDeviceInfo`, `newRoomInfo`, `newSwitchingSequenceInfo`, ... |
| -1   | Fehler: `response.errorCode`, Text in `responseMessage` |
| 3    | Passwortwechsel noetig |
| 4, 7 | neue Geraetedefinitionen bzw. Lizenzen |
| 5    | einfacher Dialog: Text in `responseMessage`, `response.buttons[]`, `response.nextCommand` |
| 6    | Schritt eines gefuehrten Ablaufs: `programmingProcess` (siehe unten) |
| 8    | Sitzung beendet |
| 12   | Einrichtungs-Assistent (`newWizzard`) |

## Wichtige Kommandos

| Kommando | Felder | Wirkung |
| -------- | ------ | ------- |
| `getAllNewInfos` | `timestamp`, `compatibilityConfigurationVersion`, `languageTranslationVersion` | alles seit `timestamp` (0 = komplett) |
| `setDeviceValue` | `deviceID`, `value` | Wert eines Teilgeraets setzen |
| `executeDeviceCommand` | `deviceID`, `deviceCommand` | **Aktion eines Geraets starten** (Namen aus `actionCommands` der Geraetedefinition) |
| `newDevice` | `radioStandard`, `deviceDesignation`, `deviceName`, `iconName`, `roomID`, ... | Anlernen starten. Virtuelle Typen werden sofort angelegt! |
| `changeDevice` | `masterDeviceID`, `masterDeviceName`, `iconName`, `roomID`, ... | Geraet bearbeiten, fehlende Felder bleiben unveraendert |
| `deleteDevice` | `masterDeviceID` | Geraet loeschen, ohne Rueckfrage |
| `getServerSettings` | – | Menue "Systemfunktionen" als Dialog (Neustart, Updates, Lizenzen) |
| `getServerInfo`, `getAllUsers`, `getLicense`, `getCompatibilityConfiguration` | – | lesen |
| `keepalive`, `logout` | – | Sitzung halten bzw. beenden |

Die Original-App kennt 92 Kommandos (u. a. `newRoom`, `changeRoom`, `deleteRoom`, `newSwitchingSequence`,
`changeSwitchingSequence`, `objectAction`, `startBackup`, `serverFactoryReset`).

Nicht senden: `newDevice` mit Geraetetyp **und** `items` – das laesst den Dienst der Box abstuerzen (startet nach ca. 15 s neu).

## Gefuehrte Ablaeufe (`programmingProcess`)

Die Box schickt jeden Schritt als Dialog:

```json
{"responseCode": 6,
 "programmingProcess": {
   "title": "Anlernvorgang",
   "text": "Ueberpruefen Sie die Drehrichtung ...",
   "items": [
     {"imageButton": {"image": "icon.Programming.Schellenberg.RC.Test.BtnUp", "requestID": 1}},
     {"imageButton": {"image": "icon.Programming.Schellenberg.RC.Test.BtnDown", "requestID": 2}},
     {"text": {"text": "Drehrichtung aendern"}},
     {"imageButton": {"image": "icon.Programming.Schellenberg.RC.Test.BtnSwitchRotation", "requestID": 3}},
     {"button": {"kind": "OK_BUTTON", "requestID": 10, "text": "Bestaetigen"}},
     {"button": {"kind": "CANCEL_BUTTON", "requestID": -6, "text": "Abbrechen"}}],
   "nextCommand": "newDeviceSchellenbergStartMotorSetUp_RotationDirection",
   "target": "ProgrammingProcess"}}
```

Die Antwort hat **kein** `command`-Feld. Der Wert von `nextCommand` ist selbst der Schluessel:

```json
{"target": "ProgrammingProcess",
 "newDeviceSchellenbergStartMotorSetUp_RotationDirection": {
   "items": [{"imageButton": {"image": "...BtnUp", "requestID": 1}}]}}
```

- `items` enthaelt das gedrueckte Element und alle Eingabe-Elemente (`textField`, `listBox`, `multiSelect`,
  `imageMultiButton`, `securityKeyPad`, `qrCode`, `location`) mit ihren Werten.
- `requestID` -1 und -3 (Abbrechen): gleiche Antwort, aber ohne `target`.
- `requestID` -2, -4, -6: die App sendet nichts und schliesst nur den Dialog.
- `nextCommand` = `"success"`: letzter Schritt, keine Antwort noetig.
- Weitere Elementarten: `text`, `caption`, `image`, `loading`, `link`, `iconButton`, `selectionButton`.

Einfache Dialoge (Code 5) beantwortet die App mit
`{"command": <nextCommand>, "buttonRequestID": <id>, "inputFields": [...], "textFieldValue": "..."}`.

## Geraetemodell

Ein physisches Geraet ist ein *Master* (`masterDeviceID`) mit Teilgeraeten (`deviceID`).
Beim Funk-Rohrmotor (`${SchellenbergRadioMotor_V2}`):

| Teilgeraet | `deviceDesignation` | Werte |
| ---------- | ------------------- | ----- |
| Motor | `${SchellenbergRadioMotor_V2}` | 0 = Stopp, 1 = Auf, 2 = Ab |
| Position | `${SchellenbergPosition_Dual}` | 0–100 % (0 = offen) |
| Stoerung | `SchellenbergFailureDevice` | 0 = ok, 4 = Endlagen unbekannt, 8 = Hall-Sensor, 16 = ueberhitzt, 32 = blockiert |
| Status | `${SchellenbergRssi}` | 0 = kein Signal … 3 = stark |

Aktionen des Motors (`executeDeviceCommand` mit der `deviceID` des Motor-Teilgeraets):

- `ConfigureRotationAndPositioningDeviceSchellenberg` – "Drehrichtung und Endlagen justieren"
- `AddRemoteControlDeviceSchellenberg` – "Handsender nachtraeglich hinzufuegen"
- `FactoryResetDeviceSchellenberg` – "Zuruecksetzen und Loeschen"

## Quellen

- LoPablo/smartFriendsApi, GimpArm/smartfriends-bridge, Black-Thunder/ioBroker.smartfriends, devwbb/RolloFriends
- SmartFriends-App 3.6.4 (`de.smart_friends.smarthome`), `assets/www/scripts/scripts.js` und `vendor.js`
