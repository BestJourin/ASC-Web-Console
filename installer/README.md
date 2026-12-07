# ASC WebUSB driver installer

`assets/driver/ASC-WebUSB-Driver-Setup.exe` is a native Windows x64 installer.
It starts installation after the user runs it and accepts Windows elevation.
It detects the connected CH347F interface with VID `1A86`, PID `55DE`, composite
interface `04`, prepares a WinUSB package and installs it through libwdi.
The serial interfaces `00` and `02` retain their current drivers.

The installer checks the actual device service after installation and reports
success only when WinUSB is selected. Running it again when WinUSB is already
installed is safe. There are no device lists, driver choices, command prompts,
Python dependencies or persistent local communication services.

The generated EXE is not signed with a publisher Authenticode certificate.
Windows may show an unknown publisher or SmartScreen prompt. The embedded
Microsoft WinUSB components are original Microsoft redistribution files.
libwdi generates and signs the device INF/CAT package for the local machine
with its documented certificate mechanism. Those signatures are distinct from
the download EXE's publisher signature.

## Build

On Windows x64 with PowerShell 5.1 or later, run this command from the project.
This is a maintainer build step, not a user setup step.

```powershell
powershell -ExecutionPolicy Bypass -File installer/build.ps1
```

The build script downloads hash-pinned libwdi 1.5.1, w64devkit 2.12.0, the
Microsoft WDK 8.0 redistribution and lessmsi 2.12.10. It extracts the MSI
without installing the WDK and builds the helper, embedded resources, static
libwdi and GUI installer. Build inputs stay in the work directory. Set
`-WorkDirectory` and `-OutputDirectory` to override their paths.

The default output is `assets/driver/ASC-WebUSB-Driver-Setup.exe` and its
`SHA256SUMS.txt`. PE timestamps and extracted-file timestamps can vary between
builds. The process is source reproducible, and it does not claim bit-identical
outputs.

## Sources and licenses

The installer and embedded libwdi are distributed under LGPL-3.0-or-later.
The complete libwdi 1.5.1 source archive used to build the EXE is provided in
`third_party/libwdi/libwdi-v1.5.1-source.zip`, alongside the GPL and LGPL texts.
The installer's complete corresponding source is in this directory. Rebuilding
with a modified libwdi archive allows replacement of the linked library.

The WinUSB redistribution files retain Microsoft's WDK redistribution license,
provided in `third_party/libwdi/WDK-License.rtf`. Compiler and MSI extraction
tools are build-time tools and are not included in the setup EXE.

- libwdi source https://github.com/pbatard/libwdi/tree/v1.5.1
- libwdi installation mechanism https://github.com/pbatard/libwdi/wiki/Usage
- Microsoft redistribution https://go.microsoft.com/fwlink/p/?LinkID=253170
- w64devkit https://github.com/skeeto/w64devkit/releases/tag/v2.12.0
- lessmsi https://github.com/activescott/lessmsi/releases/tag/v2.12.10
