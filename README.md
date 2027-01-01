# JARVIS Nexus 0.1.14.2

Windows desktop assistant: a native Qt/PySide6 interface, Russian voice and text commands, deterministic command routing, optional local Qwen 3.5 2B inference, bounded desktop/browser operations, alarms, reminders and local task context/memory. The browser extension in this snapshot is 1.0.17 (native protocol 1.0.16). This is a **source-only snapshot**, not an installer, portable binary or guarantee of universal screen control. Browser/player functionality depends on explicit permissions, supported interfaces, a verified target and a local native helper. The assistant may refuse or ask for clarification instead of guessing. See `new/JARVIS_commands.txt` for the application command catalog; entries are not evidence of live testing for every platform.

## Repository structure

- `new/main.py`, `new/jarvis/`: application code and Qt UI.
- `new/assets/browser_extension/`: exact unpacked extension source.
- `new/assets/desktop_actions/`, `new/assets/desktop_fixture/`: bounded native controls and isolated test fixture source.
- `native/browser/`: source for native browser helper components; compilation/pinning integration requires additional developer work.
- `Launcher.cs`, `Payload.cs`, `RestartHandoff.cs`, `build.py`: release build components retained for review.
- `third_party/`: license provenance and attribution.

## Developer prerequisites and checks

1. Use Windows x64, Python 3.12 and a new virtual environment (never a personal app profile). From the repository root: `py -3.12 -m venv .venv` and `.venv\Scripts\python.exe -m pip install -r new\requirements.txt -r requirements-dev.txt`. Dependencies are separately obtained from their official distribution channels; review their licenses before installing or distributing.
2. For syntax-only verification with no app execution, use `.venv\Scripts\python.exe -I -B scripts\check_source.py`. Node.js can optionally syntax-check JavaScript. This does not start the app, access a browser, use the microphone or perform Windows actions.
3. `new/config.example.json` is an independently authored generic example. To prepare an isolated development configuration, copy it to `new/config.json` (ignored by Git). Never commit real configuration, API keys, pairing records, or user data.
4. A runnable package additionally needs separately obtained compatible Qt runtime, TinyASR engine/model, Qwen model/projector and llama.cpp runtime, verified application assets and native helper executables. See source constants/pins in `new/jarvis/{qwen_runtime.py,qwen_runtime.json,tinyasr_engine.py,qt_runtime.py,browser_extension_install.py,native_pairing_service.py}`. Runtime paths and checks deliberately fail closed when required assets or hashes are absent. Do not disable these checks. The pinned helper binaries must be built/reviewed and the integrity manifests updated through a controlled release process; this source snapshot is not a reproducible end-to-end build recipe. `Start.cmd` expects a separately built release executable, not a source checkout. Do not invoke it as a test here.
5. Installing an unpacked extension is not the same as linking it to the desktop app. Only use a test browser/profile and explicit browser/Windows approvals; do not reuse copied local pairing state. For development, the source directory is `new/assets/browser_extension/`.

No speech recordings, media assets, model weights, binary runtimes, application executables, user history, profile databases, credentials, training datasets or private test logs are included. The intentionally omitted assets mean the complete UI and speech cannot be tested by launching this checkout alone.

## Licensing

The first-party JARVIS code is published for inspection without a general open-source license. Publication does not grant unrestricted permission to redistribute, modify or commercially use first-party code. Third-party components retain their original licenses; see `THIRD_PARTY_NOTICES.md`. No MIT or Apache license is asserted over this entire project.

## Publication-only privacy changes

This checkout is a sanitized derivative of the verified release. Private named routines, fixed employer service/deep links, personal assistant conversation links, personal name normalization/biography and matching legacy voice rules were removed. Generic bundle phrases remain, with empty optional `routines` in the config example. To opt in locally, select existing keys from `sites` and `apps` under `routines.work_apps`, `routines.work_sites` or `routines.wake`; empty or invalid bundles refuse. No automatic private destinations are included. Existing generic work-mode commands are unchanged. See `SOURCE_MANIFEST.json` for exact publication-only changes; the installed release is not modified.
