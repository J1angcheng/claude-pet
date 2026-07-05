"""检测用户当前在干什么。

Windows 自带 API（ctypes）+ psutil（进程名）+ pynvml（NVIDIA GPU 利用率）。
能判断：打字 / 动鼠标 / 离开 / GPU 高 / 听歌 / 上网 / 玩游戏。

听歌用 WASAPI 的全局输出音量电平（IAudioMeterInformation）：
任何程序出声（网易云、QQ音乐、浏览器 YouTube/网页音乐）都会让电平 > 0，
是最通用的"正在放音乐"信号。

GPU 利用率走 NVML（pynvml），读的是 NVIDIA 独显的真实占用——
笔记本双显卡：日常走集显时独显休眠(读数≈0)，玩游戏/渲染时独显高负载，
正好对应"显卡在拼命"。非 N 卡或拿不到 NVML 时静默降级，gpu 恒 0。
"""

import ctypes
import uuid
import warnings
from ctypes import POINTER, HRESULT, byref, c_float, c_uint32, c_ulong, c_void_p, wintypes

import psutil

# NVIDIA GPU 利用率（NVML）。非 N 卡 / 没装驱动 / 拿不到时静默降级。
try:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        import pynvml as _nvml
    _NVML_OK = True
except Exception:
    _nvml = None
    _NVML_OK = False

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_ole32 = ctypes.windll.ole32


# ---------- 通用：离开时间、光标 ----------
class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def idle_seconds():
    lii = _LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
    _user32.GetLastInputInfo(ctypes.byref(lii))
    now_ms = _kernel32.GetTickCount()
    return max(0.0, (now_ms - lii.dwTime) / 1000.0)


# ---------- WASAPI 音频电平（听歌检测） ----------
class _GUID(ctypes.Structure):
    _fields_ = [("Data1", c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


def _guid(s):
    u = uuid.UUID(s)
    return _GUID(u.time_low, u.time_mid, u.time_hi_version,
                 (ctypes.c_ubyte * 8)(*u.bytes[8:]))


_CLSID_MMDeviceEnumerator = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
_IID_IMMDeviceEnumerator = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
_IID_IAudioMeterInformation = _guid("C02216F6-8C67-4B5B-9D00-D008E73E0064")
_CLSCTX_ALL = 0x17


def _vt(obj_addr, index, restype, *argtypes):
    """读 COM 对象 vtable 里第 index 个方法，返回可调用对象。"""
    vt = c_void_p.from_address(obj_addr).value
    method = c_void_p.from_address(vt + index * ctypes.sizeof(c_void_p)).value
    return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(method)


class AudioMeter:
    """读取系统默认输出设备的峰值电平 (0.0~1.0)。失败则恒返回 0。"""

    def __init__(self):
        self._ok = False
        self._meter_addr = 0
        self._get_peak = None
        try:
            self._init()
        except Exception:
            self._ok = False

    def _init(self):
        # COM 初始化，已在其它 apartment 也没关系，忽略返回值
        _ole32.CoInitializeEx(None, 0x2)
        p_enum = c_void_p()
        hr = _ole32.CoCreateInstance(
            byref(_CLSID_MMDeviceEnumerator), None, _CLSCTX_ALL,
            byref(_IID_IMMDeviceEnumerator), byref(p_enum),
        )
        if hr != 0 or not p_enum.value:
            return
        # GetDefaultAudioEndpoint(eRender=0, eConsole=0)
        p_dev = c_void_p()
        f = _vt(p_enum.value, 4, HRESULT, c_uint32, c_uint32, POINTER(c_void_p))
        if f(p_enum.value, 0, 0, byref(p_dev)) != 0 or not p_dev.value:
            return
        # Activate(IAudioMeterInformation)
        p_meter = c_void_p()
        f = _vt(p_dev.value, 3, HRESULT, POINTER(_GUID), c_uint32, c_void_p, POINTER(c_void_p))
        if f(p_dev.value, byref(_IID_IAudioMeterInformation), _CLSCTX_ALL, None, byref(p_meter)) != 0:
            return
        if not p_meter.value:
            return
        self._meter_addr = p_meter.value
        self._get_peak = _vt(self._meter_addr, 3, HRESULT, POINTER(c_float))
        self._ok = True

    def peak(self):
        if not self._ok:
            return 0.0
        try:
            v = c_float()
            if self._get_peak(self._meter_addr, byref(v)) == 0:
                return max(0.0, min(1.0, v.value))
        except Exception:
            pass
        return 0.0


# ---------- 前台窗口：上网 / 玩游戏 ----------
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetWindowLongW.restype = ctypes.c_long

WS_CAPTION = 0x00C00000          # 有标题栏的窗口
GWL_STYLE = -16

# 常见浏览器进程名（小写，匹配子串）
_BROWSER_KEYS = (
    "chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc",
    "maxthon", "quark", "qqbrowser", "sogouexplorer", "2345explorer",
    "liebao", "yandex", "ucbrowser",
)

# 常见游戏/启动器进程名（小写，匹配子串）——想加自己的游戏就往这里塞 exe 名
_GAME_KEYS = (
    "steam", "epicgames", "origin", "ubisoft", "battle.net", "riotclient",
    "leagueclient", "league of legends", "dota", "csgo", "cs2", "valorant",
    "genshinimpact", "yuanshen", "genshin", "honkai", "starrail",
    "minecraft", "java", "overwatch", "gta", "reddead", "fallguys",
    "wuthering", "mingchao", "zenless", "umamusume", "partyanimal",
)

# 这些进程可能"无标题栏+铺满屏"但绝不是游戏（桌面/资源管理器 explorer.exe 等），
# 全屏判定时跳过它们，免得停在桌面上被误判成在玩游戏
_NOT_GAME_PROCS = ("explorer.exe",)


def _foreground_process_name():
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, byref(pid))
    try:
        return psutil.Process(pid.value).name().lower()
    except Exception:
        return ""


def _foreground_borderless_fullscreen():
    """前台是否「无标题栏(borderless) 且 铺满整块屏幕」——真正的游戏全屏。

    关键：最大化窗口虽然在屏幕边缘会超出几像素(让 left<=0、right>=cx 成立)，
    但它仍带 WS_CAPTION 标题栏样式；游戏全屏是 WS_POPUP 无标题栏。
    用这一点把「最大化的普通窗口」排除掉，避免误判成游戏。
    """
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return False
    style = _user32.GetWindowLongW(hwnd, GWL_STYLE)
    if style & WS_CAPTION:        # 有标题栏 → 是最大化窗口，不是游戏
        return False
    r = wintypes.RECT()
    if not _user32.GetWindowRect(hwnd, byref(r)):
        return False
    cx = _user32.GetSystemMetrics(0)   # SM_CXSCREEN
    cy = _user32.GetSystemMetrics(1)   # SM_CYSCREEN
    return (r.right - r.left) >= cx and (r.bottom - r.top) >= cy


# ---------- 总监控 ----------
def _is_browser(name):
    return any(k in name for k in _BROWSER_KEYS)


def _is_game(name):
    return any(k in name for k in _GAME_KEYS)


class ActivityMonitor:
    """每帧调用 tick()，拿到一份当前活动状态。"""

    def __init__(self):
        self._cursor = self._get_cursor()
        self._last_move_t = 0.0
        self._gpu_samples = []
        self._tick_count = 0
        self._audio = AudioMeter()
        self._audio_level = 0.0     # 平滑后的电平，避免跟着节拍忽高忽低
        # NVIDIA 独显 handle（NVML）；拿不到就 gpu 恒 0
        self._gpu_handle = None
        if _NVML_OK:
            try:
                _nvml.nvmlInit()
                self._gpu_handle = _nvml.nvmlDeviceGetHandleByIndex(0)
            except Exception:
                self._gpu_handle = None

    @staticmethod
    def _get_cursor():
        pt = _POINT()
        _user32.GetCursorPos(ctypes.byref(pt))
        return (pt.x, pt.y)

    def tick(self, now):
        """now: 当前时间戳（秒），由主循环 time.perf_counter() 传入。

        返回 dict:
            idle    离开秒数
            typing  True=正在打字
            mouse   True=正在动鼠标
            cursor  (x, y) 光标屏幕坐标
            gpu     GPU 占用百分比（NVIDIA 独显，约 3 秒平均；非 N 卡恒 0）
            music   True=系统正在出声（听歌）
            browse  True=前台是浏览器
            game    True=前台全屏且不是浏览器（玩游戏）
        """
        cur = self._get_cursor()
        if cur != self._cursor:
            self._cursor = cur
            self._last_move_t = now

        self._tick_count += 1
        if self._tick_count % 6 == 0:
            if self._gpu_handle is not None:
                try:
                    u = _nvml.nvmlDeviceGetUtilizationRates(self._gpu_handle)
                    self._gpu_samples.append(float(u.gpu))
                    self._gpu_samples = self._gpu_samples[-10:]
                except Exception:
                    pass
        gpu = sum(self._gpu_samples) / max(1, len(self._gpu_samples))

        # 音频电平：缓慢衰减 + 取峰值，> 阈值视为放音乐
        peak = self._audio.peak()
        self._audio_level = max(peak, self._audio_level * 0.90)
        music = self._audio_level > 0.012

        fg = _foreground_process_name()
        browse = _is_browser(fg)
        # 游戏：要么是已知游戏进程，要么是无标题栏的真全屏（且不是浏览器、不是桌面/资源管理器）
        not_game = fg in _NOT_GAME_PROCS
        game = _is_game(fg) or (not not_game and _foreground_borderless_fullscreen() and not browse)

        idle = idle_seconds()
        mouse_active = (now - self._last_move_t) < 0.25
        any_input = idle < 0.5
        typing = any_input and not mouse_active

        return {
            "idle": idle,
            "typing": typing,
            "mouse": mouse_active,
            "cursor": cur,
            "gpu": gpu,
            "music": music,
            "browse": browse,
            "game": game,
        }
