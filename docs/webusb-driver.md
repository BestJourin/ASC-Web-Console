# Windows USB 驱动安装

首次在 Windows 10/11 x64 使用时安装一次驱动，之后通过公网网页连接设备。

[下载 ASC USB 驱动安装程序](../assets/driver/ASC-WebUSB-Driver-Setup.exe)

1. 插入 CH347F USB 转 IIC 适配器，关闭正在使用它的其他软件。
2. 下载并运行 `ASC-WebUSB-Driver-Setup.exe`，允许 Windows 管理员确认。
3. 安装程序自动识别并配置本型号的 IIC 接口。按安装器显示的结果完成安装。
4. 回到桌面 Chrome 或 Edge 的 HTTPS 控制台，选择 USB-IIC，点击“连接设备”，在浏览器弹窗中选择 CH347。

此安装程序匹配 `VID 1A86 / PID 55DE / MI 04`，将 SPI/I2C/JTAG 接口绑定到 WinUSB。MI 00、MI 02 的串口驱动保留。安装器源码、构建方法及 libwdi 许可证在仓库 `installer/` 中。

驱动使用 Windows 内置的 WinUSB。当前安装 EXE 尚无发布者 Authenticode 签名，Windows 可能显示未知发布者或 SmartScreen 提示。安装驱动需要管理员确认，网页连接需要浏览器授权。

## 使用官方软件

WinUSB 与 WCH DLL 使用不同的接口驱动。切换为 WinUSB 后，官方软件的 IIC 功能需要为同一接口恢复 WCH 驱动。

在设备管理器中找到该接口，选择“更新驱动程序 → 浏览我的电脑 → 让我从可用驱动程序列表中选取”，选择已安装的 WCH 驱动。若列表中没有 WCH 驱动，使用 WCH 官方安装包恢复。

[WCH 官方驱动安装包](https://www.wch.cn/downloads/CH341PAR_ZIP.html)

WCH 的 ZIP 包含多个 Windows 版本和架构的驱动，以及 DLL、头文件和链接库。使用 WCH DLL 方案时，解压后运行其中的 `CH341PAR/SETUP.EXE`，由安装程序选择适合系统的文件。WebUSB 的首次安装使用本页上方的单个 EXE。

## 连接失败

浏览器能选择 CH347 表示找到了 USB 适配器。ASC 寄存器读写还取决于从地址、BSL、电平、供电和 SDA/SCL/DGND 接线。网页默认先直接读取一个已定义的 16 位寄存器，以确认 IIC 芯片确实应答。

每个寄存器读取两个字节。网页会检查地址和数据应答，在失败后尝试发送 STOP 并释放接口，且不会自动重试写入。若总线仍被拉低，按评估板手册断电重启。SDA/SCL 波形可以进一步判断没有应答、总线被占用或时序异常的原因。

Windows 的 WinUSB 接口要求见 [Chrome 官方说明](https://developer.chrome.com/docs/capabilities/build-for-webusb)。驱动安装机制采用 [libwdi](https://github.com/pbatard/libwdi)。
