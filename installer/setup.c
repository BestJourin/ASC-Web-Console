/* SPDX-License-Identifier: LGPL-3.0-or-later
 * ASC WebUSB driver setup. Uses libwdi, Copyright Pete Batard and contributors.
 */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include <commctrl.h>
#include <objbase.h>
#include <stdio.h>
#include <stdint.h>
#include <wchar.h>
#include "libwdi.h"

#define WM_SETUP_DONE (WM_APP + 1)
#define TARGET_VID 0x1a86
#define TARGET_PID 0x55de
#define TARGET_MI 4

static HWND main_window, status_text, install_button, progress_bar;
static HFONT ui_font;
static BOOL installing = FALSE;
static BOOL chinese = FALSE;
static wchar_t result_text[1400];
static int result_code = 0;

static const wchar_t *text(const wchar_t *en, const wchar_t *zh) {
    return chinese ? zh : en;
}

static BOOL matches_target(const struct wdi_device_info *device) {
    return device->vid == TARGET_VID && device->pid == TARGET_PID
        && device->is_composite && device->mi == TARGET_MI;
}

static void set_result(int code, const wchar_t *message) {
    result_code = code;
    wcsncpy(result_text, message, sizeof(result_text) / sizeof(result_text[0]) - 1);
}

static DWORD WINAPI install_worker(void *unused) {
    struct wdi_device_info *devices = NULL, *device;
    struct wdi_options_create_list list_options = {0};
    struct wdi_options_prepare_driver prepare_options = {0};
    struct wdi_options_install_driver install_options = {0};
    wchar_t temporary[MAX_PATH], directory[MAX_PATH], guid_text[40];
    char utf8_directory[MAX_PATH * 4];
    GUID directory_guid;
    int status, found = 0;
    (void)unused;
    list_options.list_all = TRUE;
    list_options.trim_whitespaces = TRUE;
    wdi_set_log_level(WDI_LOG_LEVEL_WARNING);
    status = wdi_create_list(&devices, &list_options);
    if (status != WDI_SUCCESS) {
        set_result(status, text(L"Unable to inspect USB devices. Reconnect the adapter and try again.", L"无法读取 USB 设备。请重新插入适配器后重试。"));
        goto finished;
    }
    for (device = devices; device; device = device->next) {
        if (matches_target(device)) found++;
    }
    if (!found) {
        set_result(WDI_ERROR_NO_DEVICE, text(L"CH347F adapter not found. Plug it in, close other tools using it, then click Install driver again.", L"未找到 CH347F 适配器。请插入设备、关闭占用它的软件，再点击安装驱动。"));
        goto finished;
    }
    if (GetTempPathW(MAX_PATH, temporary) == 0 || CoCreateGuid(&directory_guid) != S_OK
        || StringFromGUID2(&directory_guid, guid_text, 40) == 0) {
        set_result(WDI_ERROR_RESOURCE, text(L"Cannot create the driver installation folder.", L"无法创建驱动安装目录。"));
        goto finished;
    }
    if (swprintf(directory, MAX_PATH, L"%lsASC-WebUSB-%ls", temporary, guid_text) < 0
        || !CreateDirectoryW(directory, NULL)
        || !WideCharToMultiByte(CP_UTF8, 0, directory, -1, utf8_directory, sizeof(utf8_directory), NULL, NULL)) {
        set_result(WDI_ERROR_RESOURCE, text(L"Cannot create the driver installation folder.", L"无法创建驱动安装目录。"));
        goto finished;
    }
    prepare_options.driver_type = WDI_WINUSB;
    prepare_options.vendor_name = "Sivy ASC";
    prepare_options.device_guid = "{E869D19C-B5C8-43C9-957C-BA4D9427DBBD}";
    install_options.hWnd = main_window;
    install_options.pending_install_timeout = 120000;
    for (device = devices; device; device = device->next) {
        if (!matches_target(device)) continue;
        if (device->driver && _stricmp(device->driver, "WinUSB") == 0) continue;
        status = wdi_prepare_driver(device, utf8_directory, "asc_webusb.inf", &prepare_options);
        if (status == WDI_SUCCESS) {
            status = wdi_install_driver(device, utf8_directory, "asc_webusb.inf", &install_options);
        }
        if (status != WDI_SUCCESS) {
            wchar_t detail[700];
            MultiByteToWideChar(CP_UTF8, 0, wdi_strerror(status), -1, detail, 700);
            swprintf(result_text, 1400, text(
                L"Driver installation failed (%d): %ls\r\nClose other USB tools, reconnect the adapter and try again.\r\nInstallation files: %ls",
                L"驱动安装失败（%d）：%ls\r\n请关闭其他 USB 工具，重新插入适配器后重试。\r\n安装文件目录：%ls"), status, detail, directory);
            result_code = status;
            goto finished;
        }
    }
    /* Verify the device service after installation instead of trusting an exit code. */
    wdi_destroy_list(devices);
    devices = NULL;
    status = wdi_create_list(&devices, &list_options);
    found = 0;
    if (status == WDI_SUCCESS) {
        for (device = devices; device; device = device->next) {
            if (matches_target(device)) {
                found++;
                if (!device->driver || _stricmp(device->driver, "WinUSB") != 0) {
                    set_result(WDI_ERROR_IO, text(L"Windows has not confirmed WinUSB yet. Reconnect the adapter and run this installer again.", L"Windows 尚未确认 WinUSB 驱动。请重新插入适配器后再次运行安装程序。"));
                    goto finished;
                }
            }
        }
    }
    if (!found) {
        set_result(WDI_ERROR_NO_DEVICE, text(L"The adapter disconnected during setup. Reconnect it and try again.", L"安装过程中适配器已断开，请重新插入后重试。"));
        goto finished;
    }
    set_result(0, text(L"WinUSB is ready. Return to the webpage, click Connect device and select CH347F.\r\nYou can close this installer.", L"WinUSB 驱动已就绪。返回网页，点击连接设备并选择 CH347F。\r\n现在可以关闭安装程序。"));
finished:
    if (devices) wdi_destroy_list(devices);
    PostMessageW(main_window, WM_SETUP_DONE, 0, 0);
    return 0;
}

static void start_installation(void) {
    HANDLE worker;
    if (installing) return;
    installing = TRUE;
    EnableWindow(install_button, FALSE);
    SetWindowTextW(status_text, text(L"Installing WinUSB for CH347F I2C. Keep the adapter connected…", L"正在为 CH347F IIC 接口安装 WinUSB，请保持适配器连接…"));
    SendMessageW(progress_bar, PBM_SETMARQUEE, TRUE, 30);
    worker = CreateThread(NULL, 0, install_worker, NULL, 0, NULL);
    if (worker) CloseHandle(worker);
    else {
        set_result(WDI_ERROR_RESOURCE, text(L"Unable to start setup. Close the installer and try again.", L"无法启动安装，请关闭安装程序后重试。"));
        PostMessageW(main_window, WM_SETUP_DONE, 0, 0);
    }
}

static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
    switch (message) {
    case WM_CREATE: {
        HWND label = CreateWindowW(L"STATIC", text(
            L"Set up browser access to the connected CH347F USB-I2C adapter.",
            L"为连接的 CH347F USB-IIC 适配器设置网页访问驱动。"), WS_CHILD | WS_VISIBLE, 24, 22, 532, 35, window, NULL, NULL, NULL);
        SendMessageW(label, WM_SETFONT, (WPARAM)ui_font, TRUE);
        label = CreateWindowW(L"STATIC", text(
            L"The installer automatically selects VID 1A86 / PID 55DE / interface 04.\r\nRS-485 and UART interfaces keep their existing drivers.\r\nVendor I2C applications require restoring the WCH driver for interface 04.",
            L"自动识别 VID 1A86 / PID 55DE / 接口 04。\r\nRS-485 和 UART 串口保留原驱动。\r\n切回厂商 IIC 软件时，需为接口 04 恢复 WCH 驱动。"), WS_CHILD | WS_VISIBLE, 24, 64, 532, 74, window, NULL, NULL, NULL);
        SendMessageW(label, WM_SETFONT, (WPARAM)ui_font, TRUE);
        status_text = CreateWindowW(L"STATIC", text(L"Connect the adapter, close other USB tools, then install the driver.", L"请插入适配器、关闭其他 USB 工具，然后安装驱动。"), WS_CHILD | WS_VISIBLE, 24, 150, 532, 100, window, NULL, NULL, NULL);
        SendMessageW(status_text, WM_SETFONT, (WPARAM)ui_font, TRUE);
        progress_bar = CreateWindowExW(0, PROGRESS_CLASSW, NULL, WS_CHILD | WS_VISIBLE | PBS_MARQUEE, 24, 258, 532, 14, window, NULL, NULL, NULL);
        install_button = CreateWindowW(L"BUTTON", text(L"Install driver", L"安装驱动"), WS_CHILD | WS_VISIBLE | BS_DEFPUSHBUTTON, 398, 286, 158, 36, window, (HMENU)1, NULL, NULL);
        SendMessageW(install_button, WM_SETFONT, (WPARAM)ui_font, TRUE);
        return 0;
    }
    case WM_COMMAND:
        if (LOWORD(wparam) == 1) {
            if (result_code == 0 && GetWindowLongPtrW(install_button, GWLP_USERDATA)) DestroyWindow(window);
            else start_installation();
        }
        return 0;
    case WM_SETUP_DONE:
        installing = FALSE;
        SendMessageW(progress_bar, PBM_SETMARQUEE, FALSE, 0);
        SetWindowTextW(status_text, result_text);
        SetWindowLongPtrW(install_button, GWLP_USERDATA, result_code == 0);
        SetWindowTextW(install_button, result_code == 0 ? text(L"Close", L"关闭") : text(L"Try again", L"重试"));
        EnableWindow(install_button, TRUE);
        return 0;
    case WM_CLOSE:
        if (installing) return 0;
        DestroyWindow(window);
        return 0;
    case WM_DESTROY:
        PostQuitMessage(result_code == 0 ? 0 : 1);
        return 0;
    }
    return DefWindowProcW(window, message, wparam, lparam);
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, wchar_t *command_line, int show) {
    WNDCLASSW window_class = {0};
    INITCOMMONCONTROLSEX controls = {sizeof(controls), ICC_PROGRESS_CLASS};
    MSG message;
    (void)previous; (void)command_line;
    chinese = PRIMARYLANGID(GetUserDefaultUILanguage()) == LANG_CHINESE;
    InitCommonControlsEx(&controls);
    ui_font = CreateFontW(-16, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
    window_class.lpfnWndProc = window_proc;
    window_class.hInstance = instance;
    window_class.lpszClassName = L"SivyAscWebUsbSetup";
    window_class.hCursor = LoadCursorW(NULL, IDC_ARROW);
    window_class.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
    if (!RegisterClassW(&window_class)) return 1;
    main_window = CreateWindowExW(0, window_class.lpszClassName, text(L"ASC WebUSB Driver Setup", L"ASC WebUSB 驱动安装"), WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX, CW_USEDEFAULT, CW_USEDEFAULT, 594, 370, NULL, NULL, instance, NULL);
    if (!main_window) return 1;
    ShowWindow(main_window, show);
    UpdateWindow(main_window);
    start_installation();
    while (GetMessageW(&message, NULL, 0, 0) > 0) {
        if (!IsDialogMessageW(main_window, &message)) {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
    }
    DeleteObject(ui_font);
    return (int)message.wParam;
}
