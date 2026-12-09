# 🛡️ RobloxChat by Red65 Studio

RobloxChat is a Windows chat overlay for gamers and developers. It stays above other windows and lets you bring the chat input into focus with a global hotkey, so you can communicate without constantly switching away from a game or another application.

## ✨ Features

- **Always-on-top chat overlay:** Open the chat input with `/` or `Numpad /` while using other applications.
- **Client-side encrypted messaging:** Message contents are encrypted on the client before they are sent to the service.
- **Private rooms and access approval:** Create a room and share its invitation key, or enter a key shared with you. The room creator approves join requests and manages participant access.
- **Private messages:** Send direct messages to individual room participants.
- **Encrypted file sharing:** File contents are prepared and encrypted on the client before upload. Transfer progress and file status are shown in the interface.
- **Voice calls:** Make audio calls using WebRTC, with selectable microphone and speaker devices, microphone mute, and deafen controls.
- **Russian and English interface:** Choose the interface language on first launch, before entering your display name. You can change it later in Settings.
- **Startup update checks:** The client checks GitHub Releases before enabling chat interaction. Critical updates are mandatory, and the service independently enforces its minimum supported client version.
- **No phone number or email required:** Room access uses a client-generated user identity and device authentication rather than phone- or email-based registration.

## 🔒 Security & Privacy

### Message and file encryption

RobloxChat encrypts message and file contents on the client before transmitting them to the service. In normal operation, the service receives encrypted payloads and does not receive the room secret needed to decrypt them.

The service still processes operational metadata required to deliver messages and manage rooms. This may include room identifiers, user and device identifiers, membership and delivery information, timestamps, file metadata, connection details, and network information such as IP addresses. RobloxChat therefore does not claim that the service is metadata-free or that no information about connections is visible to the service operator or hosting provider.

A person who has the room invitation key can request to join the room, but the room creator must approve the request before access is granted. Share invitation keys only with people you intend to invite. Encryption cannot protect data on a compromised device, prevent an authorized participant from copying content, or stop someone from taking screenshots or recording their screen.

Voice calls use WebRTC audio. The message/file encryption description above should not be interpreted as a separate guarantee about voice-call confidentiality or identity verification.

### File safety

Treat files received from other participants as untrusted. RobloxChat includes local file-handling and warning features, but these are not a guarantee that every malicious file will be detected. Keep Microsoft Defender or another trusted endpoint-protection product enabled, and do not open files you were not expecting.

### Device and room access

Room creators approve participants and can manage access to their rooms. The client also uses device authentication for protected room operations. Keep your room invitation key and device credentials private. If you suspect that a device or room key has been compromised, stop using that room and create a new one.

### Administrator privileges

RobloxChat does not require administrator privileges for ordinary use. Windows may restrict global hotkeys across applications running at different privilege levels. If the hotkey does not work while a game is running with elevated privileges, try running RobloxChat at the same privilege level as that game.

## 📂 Open Source

The RobloxChat **client** source code is available in the [`src/`](src/) directory of this repository under the MIT License. You can review, modify, and build the client in accordance with the license.

The repository keeps application source code separate from its documentation and configuration example:

- `src/` — client source code.
- `config.example.py` — example client configuration.
- `README.md` — project documentation.
- `LICENSE` — MIT License.
- `.gitignore` — files and directories excluded from Git tracking.

The production server application and deployment configuration are maintained separately and are not included in this client repository.

### Client configuration

The repository includes `config.example.py` in its root directory as an example configuration file. It does not contain the production configuration.

To configure the client for your own compatible service:

1. Rename `config.example.py` to `config.py`.
2. Open `config.py` and find the `SERVERS_DATA` setting.
3. Add the URLs of the compatible servers you operate, following the structure of the example configuration.
4. Save the file and use it as the client's configuration.

The client expects compatible server endpoints and behavior. Simply adding a URL does not turn an arbitrary web server into a compatible RobloxChat service.

Do not put API tokens, proxy secrets, TURN credentials, private keys, or other credentials in client code or in a public repository. Any endpoint required by a client is visible to users and should not be treated as a secret.

## 🚀 How to Use

1. **Download:** Get the latest published Windows executable from the [Releases](https://github.com/ChipsMaker/Roblox-Chat/releases) page.
2. **Launch:** Start `RobloxChat.exe`. The client checks for updates before enabling chat interaction.
3. **Choose a language:** On the first launch, select **Русский** or **English**. This screen appears before the display-name prompt.
4. **Set your display name:** Enter the name you want other participants to see.
5. **Create or join a room:** Create a room and share its invitation key with the people you want to invite, or enter a key shared with you. The room creator must approve incoming join requests.
6. **Start chatting:** Press `/` or `Numpad /` to bring the chat input into focus. You can also focus the input directly with the mouse.
7. **Use additional features:** Open Settings to change the interface language, choose microphone and speaker devices, configure preferences, and manage the download location. Use the call and file controls when needed.

## 🛠️ Requirements

- Windows 10 or Windows 11.
- Internet connection.
- Microphone and speakers/headphones for voice calls (optional for text chat).
- Windowed or borderless mode is recommended when using the overlay inside games. Exclusive-fullscreen applications may appear above other windows.

> [!NOTE]
> RobloxChat is an independent project by Red65 Studio. It is not affiliated with, authorized, maintained, sponsored, or endorsed by Roblox Corporation.
