# libwdi and WinUSB redistribution

The Windows installer links libwdi 1.5.1 under LGPL-3.0-or-later.

- Copyright 2010–2023 Pete Batard and other libwdi contributors.
- Original project https://github.com/pbatard/libwdi/tree/v1.5.1
- The corresponding original source archive is included as
  `libwdi-v1.5.1-source.zip`.
- `COPYING` and `COPYING-LGPL` contain the GPLv3 and LGPLv3 license terms.
- The application's corresponding source, resource, manifest and complete
  build instructions are in `installer/`.

The setup EXE embeds the original x64 `WdfCoInstaller01011.dll` and
`winusbcoinstaller2.dll` from the Microsoft WDK 8.0 redistribution package.
Those components retain their Microsoft license, included as `WDK-License.rtf`.
The build obtains the redistribution from Microsoft's official link and
verifies its SHA-256 before extraction.

No proprietary WCH DLL or driver is embedded in this setup EXE. WinUSB is the
Windows driver used for the CH347F SPI/I2C/JTAG interface after installation.
