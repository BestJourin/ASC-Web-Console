# CH347 WebUSB protocol sources

The ASC implementation in `usb_transport.js` uses CH347F command definitions
and register transactions verified against WCH's public Linux driver.

- I2C stream commands and ACK handling
  https://github.com/WCHSoftGroup/ch34x_mphsi_master_linux/blob/main/driver/ch34x_mphsi_master_i2c.c
- CH347F interface selection and I2C pin function switch
  https://github.com/WCHSoftGroup/ch34x_mphsi_master_linux/blob/main/driver/ch34x_mphsi_master_usb.c
- Command values and speed codes
  https://github.com/WCHSoftGroup/ch34x_mphsi_master_linux/blob/main/driver/ch34x_mphsi.h

CH347F truncated-NACK handling and the WebUSB transport approach were adapted
from the MIT-licensed atiic 1.8.17 CH347 adapter by aGuegu.

https://github.com/aguegu/atiic/tree/main/src/adapters/ch347

The inspected npm release was `atiic@1.8.17`, with tarball SHA-1
`c7afea4da0a758fa96a84297b2efcb42b142e5a1`. The console loads no external
JavaScript dependency at runtime.

The ASC-specific two-packet write sequence and its 2 ms register-to-data
settling interval were added after actual-board testing on 2026-12-08. Both
packets retain one I2C START/STOP transaction; this compatibility timing is not
a timing requirement inferred from the upstream driver. Validation is recorded
in `docs/i2c-validation-20261208.md`.

## atiic license

MIT License

Copyright (c) 2026 aGuegu

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
