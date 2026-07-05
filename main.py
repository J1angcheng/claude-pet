"""Claude Code 桌宠主程序。

透明置顶窗口 + 像素图渲染 + 状态机驱动的动画 + 配饰。
状态优先级：睡觉 > 玩游戏 > 上网 > 冒汗(GPU高) > 打字 > 动鼠标 > 待机。
听歌的耳机/音符是「叠加层」——无论你在哪个状态，只要系统在出声就戴上耳机。

运行：  python main.py
退出：  右键 -> 退出
移动：  鼠标按住它拖动
"""

import math
import random
import sys
import time

from PySide6.QtCore import Qt, QRect, QRectF, QTimer, QPoint
from PySide6.QtGui import QColor, QPen, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QWidget

import mascot
from activity import ActivityMonitor

CELL = 9                   # 每个像素格在屏幕上的边长（调大调小整体缩放）
PET_W, PET_H = mascot.W * CELL, mascot.H * CELL          # 144 x 90
WIN_W, WIN_H = PET_W + 56, PET_H + 80                    # 留白：耳机头带/音符/Zzz/抖动

SLEEP_AFTER = 25.0         # 离开多少秒后睡觉
GPU_HIGH = 75.0            # GPU(NVIDIA独显) 占用多少算"显卡在拼命"
FPS = 20                   # 动画帧率

EYE_COLS = (4, 11)
EYE_TOP_ROW = 2

# 侦探/猎鹿帽像素图（12 列 × 5 行）：'#'=帽身, 'b'=帽带, '.'=空
# 第 3 行是帽檐（坐在头顶），第 5 行两侧下扣 = 猎鹿帽标志特征
HAT_GRID = [
    "...######...",   # 帽冠顶
    ".##########.",   # 帽冠
    "##bbbbbbbb##",   # 帽冠底 + 帽带
    "############",   # 帽檐（盖在头顶）
    "##........##",   # 帽檐两侧下扣
]

# 配饰配色
HEADPHONE = (54, 116, 214)
HEADPHONE_HI = (96, 152, 232)
HAT = (58, 58, 70)            # 侦探帽（深炭色，区别于纯黑眼睛）
HAT_BAND = (150, 110, 60)     # 浅棕帽带
HANDLE = (104, 74, 42)        # 放大镜手柄
LENS_RIM = (28, 22, 18)
LENS_GLASS = (190, 220, 240)
PAD_BODY = (60, 66, 80)
PAD_DARK = (40, 44, 54)
BTN_A = (232, 86, 86)
BTN_B = (86, 188, 232)
NOTE = (54, 116, 214)
NOTE2 = (96, 152, 232)

# ---- 点击互动反应 ----
REACT_DUR = 1.6                      # 每个反应持续秒数
REACTS = ("heart", "surprise", "dizzy", "cheer")
HEART = (235, 80, 110)
BANG = (240, 90, 90)
STAR = (255, 220, 90)
SPARK = (255, 230, 120)
WHITE = (255, 255, 255)
DARK = (20, 20, 20)
# 小符号像素图（'#'=涂色），用 _draw_symbol 按比例盖到画布上
HEART_GRID = (
    ".##.##.",
    "#######",
    "#######",
    ".#####.",
    "..###..",
    "...#...",
)
BANG_GRID = (
    "##",
    "##",
    "##",
    "..",
    "##",
)
STAR_GRID = (
    "..#..",
    ".###.",
    "#####",
    ".###.",
    "..#..",
)


class Pet(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Claude 桌宠")
        self.resize(WIN_W, WIN_H)
        self._place_bottom_right()

        self.mon = ActivityMonitor()
        self.t0 = time.perf_counter()
        self.state = "idle"
        self.music = False
        self.head_dx = 0
        self.head_dy = 0
        self._drag = None
        self._press_at = None       # 左键按下位置：用来区分"点一下"还是"拖动"
        self._drag_moved = False
        self.react = None           # 当前点击反应：None / heart / surprise / dizzy / cheer
        self.react_until = 0.0      # 反应结束时刻（perf_counter - t0）

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(int(1000 / FPS))

    def _place_bottom_right(self):
        screen = QApplication.primaryScreen()
        ag = screen.availableGeometry()
        self.move(ag.right() - WIN_W - 30, ag.bottom() - WIN_H - 10)

    # ---- 交互 ----
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.pos()
            self._press_at = e.globalPosition().toPoint()
            self._drag_moved = False

    def mouseMoveEvent(self, e):
        if self._drag is not None and (e.buttons() & Qt.LeftButton):
            cur = e.globalPosition().toPoint()
            # 移动超过几像素就算"拖动"，不再算"点一下"
            if self._press_at is not None and (cur - self._press_at).manhattanLength() > 6:
                self._drag_moved = True
            self.move(cur - self._drag)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and not self._drag_moved:
            self._poke()             # 没拖动 = 纯点了一下
        self._drag = None
        self._press_at = None

    def _poke(self):
        """被点了一下：随机来一个反应动画（点醒睡觉的它也走这里）。"""
        now = time.perf_counter() - self.t0
        choices = [r for r in REACTS if r != self.react]   # 尽量不连着同一个
        self.react = random.choice(choices)
        self.react_until = now + REACT_DUR
        self.update()

    def _react_active(self, now):
        return self.react is not None and now < self.react_until

    def contextMenuEvent(self, e):
        m = QMenu(self)
        m.addAction(f"现在状态：{self._state_cn()}").setEnabled(False)
        m.addSeparator()
        a_quit = m.addAction("退出")
        if m.exec(e.globalPos()) is a_quit:
            self.close()

    def _state_cn(self):
        return {
            "idle": "待机", "focus": "看你打字", "look": "盯着鼠标",
            "sleep": "睡着了", "sweat": "显卡冒汗",
            "browse": "在上网", "game": "在玩游戏",
        }.get(self.state, self.state)

    # ---- 主循环 ----
    def tick(self):
        now = time.perf_counter() - self.t0
        if self.react is not None and now >= self.react_until:
            self.react = None      # 反应时间到，恢复正常
        info = self.mon.tick(now)
        self._decide(info)
        self.update()

    def _decide(self, info):
        # 优先级：睡觉 > 玩游戏 > 上网 > GPU高 > 打字 > 鼠标 > 待机
        if info["idle"] > SLEEP_AFTER:
            self.state = "sleep"
        elif info["game"]:
            self.state = "game"
        elif info["browse"]:
            self.state = "browse"
        elif info["gpu"] >= GPU_HIGH:
            self.state = "sweat"
        elif info["typing"]:
            self.state = "focus"
        elif info["mouse"]:
            self.state = "look"
        else:
            self.state = "idle"

        # 听歌是叠加层，独立于基础状态
        self.music = info["music"]

        # 转头：根据光标相对身体中心的位置偏最多 1 格（待机/盯鼠标时生效）
        cx = self.geometry().center().x()
        if info["cursor"][0] > cx + 20:
            self.head_dx = 1
        elif info["cursor"][0] < cx - 20:
            self.head_dx = -1
        else:
            self.head_dx = 0
        # 上下看：用身体垂直中心做参考（窗口里身体靠下，上方留白给帽子/Zzz）
        body_cy = self.pos().y() + (WIN_H - PET_H - 8) + PET_H // 2
        if info["cursor"][1] < body_cy - 20:
            self.head_dy = -1
        elif info["cursor"][1] > body_cy + 20:
            self.head_dy = 1
        else:
            self.head_dy = 0

    # ---- 绘制 ----
    def paintEvent(self, _e):
        # 每帧渲染到独立 pixmap（从全透明重画），再用 Source 模式整块替换到窗口。
        # 配合关闭抗锯齿，所有像素要么全不透明要么全透明，彻底杜绝半透明残影/方块。
        pix = QPixmap(self.size())
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing, False)   # 像素硬边
        now = time.perf_counter() - self.t0

        react_on = self._react_active(now)
        grid = self._grid_for_state(now)
        ox, oy = self._motion(now)
        if react_on:                      # 反应再加一层动作（跳/晃）
            rx, ry = self._react_motion(now)
            ox += rx; oy += ry
        X = (WIN_W - PET_W) // 2 + ox          # 吉祥物左上角
        Y = WIN_H - PET_H - 8 + oy

        # 1. 身体（含眼睛/闭眼）
        self._draw_grid(p, grid, X, Y)
        # 2. 玩游戏：身前手柄（盖住腿，像抱着；按键还会闪）
        if self.state == "game":
            self._draw_controller(p, X, Y, now)
        # 3. 上网：侦探帽 + 放大镜
        if self.state == "browse":
            self._draw_detective(p, X, Y)
        # 头部随鼠标转头的水平偏移：耳机要跟着头一起动，做成一体的（反应期间正脸，不偏）
        hx = self.head_dx * CELL if (self.state in ("idle", "look") and not react_on) else 0
        # 4. 听歌：耳机（叠在最上层；跟着头偏移）——游戏时不出，游戏自己的声音不算听歌
        show_music = self.music and self.state != "game"
        if show_music:
            self._draw_headphones(p, X + hx, Y)
        # 5. 浮动效果：反应期间换成反应的浮窗，平时才是 Zzz/汗/音符
        if react_on:
            if self.react == "surprise":
                self._draw_wide_eyes(p, X, Y)     # 惊讶：盖一对圆睁大眼
            self._draw_react(p, X, Y, now)
        else:
            if show_music and self.state != "sleep":
                self._draw_note(p, X + hx, Y, now)
            if self.state == "sleep":
                self._draw_zzz(p, X, Y, now)
            elif self.state == "sweat":
                self._draw_sweat(p, X, Y, now)
        p.end()

        # Source 模式整块替换：窗口像素 = pixmap 像素，不可能残留上一帧
        wp = QPainter(self)
        wp.setCompositionMode(QPainter.CompositionMode_Source)
        wp.drawPixmap(0, 0, pix)

    def _grid_for_state(self, now):
        # 反应期间一律正脸睁眼（被你点了，看着你）
        if self._react_active(now):
            return mascot.BASE
        g = mascot.BASE
        if self.state in ("idle", "look"):
            g = mascot.shift_head(g, self.head_dx)
            g = mascot.look_vertical(g, self.head_dy)   # 眼睛上下看（左右转头之上再叠一层）
        if self.state == "sleep":
            g = mascot.sleep_eyes(g)
        elif self.state in ("idle", "focus") and self._blink_now(now):
            g = mascot.blink(g)
        return g

    @staticmethod
    def _blink_now(now):
        return (now % 4.0) < 0.12

    def _motion(self, now):
        """整体偏移 (ox, oy)，制造呼吸 / 摇摆 / 抖动。幅度故意调大，别让它定住。"""
        s = self.state
        if s == "idle":
            ox = round(1.5 * math.sin(now * 1.2))
            oy = round(2.5 * math.sin(now * 1.6))
            oy -= self._hop(now, 6.0, 6)            # 每 6 秒原地小跳一下
        elif s == "focus":
            ox, oy = round(1.0 * math.sin(now * 7)), round(1.5 * math.sin(now * 9))
        elif s == "sleep":
            ox, oy = round(0.6 * math.sin(now * 0.7)), round(2.0 * math.sin(now * 0.9))
        elif s == "look":
            ox, oy = round(1.0 * math.sin(now * 2.2)), round(1.5 * math.sin(now * 2.0))
        elif s == "sweat":
            ox, oy = round(2.0 * math.sin(now * 30)), round(1.2 * math.sin(now * 28))
        elif s == "game":
            ox, oy = round(1.5 * math.sin(now * 5)), round(2.5 * math.sin(now * 8))   # 兴奋
        elif s == "browse":
            ox, oy = round(1.0 * math.sin(now * 1.5)), round(2.0 * math.sin(now * 1.8))
        else:
            ox, oy = 0, 0
        # 听歌叠加：跟着节奏点头 + 摇摆（睡觉就不点了，老老实实睡）
        if self.music and s != "sleep":
            ox += round(1.5 * math.sin(now * 1.7))
            oy += round(2.0 * math.sin(now * 3.5))
        return ox, oy

    @staticmethod
    def _hop(now, period, height):
        """每 period 秒原地跳一次：前 0.45 秒走一个上拱弧，其余时间为 0。"""
        ph = now % period
        if ph < 0.45:
            return round(height * math.sin(math.pi * ph / 0.45))
        return 0

    def _react_motion(self, now):
        """点击反应给身体加的动作（叠加在状态动作之上）。"""
        rem = self.react_until - now
        prog = 1.0 - max(0.0, rem) / REACT_DUR      # 0 -> 1
        r = self.react
        if r == "heart":
            return 0, -round(2 * math.sin(now * 6))               # 开心小颠
        if r == "surprise":
            if prog < 0.3:                                        # 吓一跳：先蹦起来
                return 0, -round(14 * math.sin(math.pi * prog / 0.3))
            return 0, 0
        if r == "dizzy":
            return round(3 * math.sin(now * 12)), round(math.sin(now * 10))   # 晕着晃
        if r == "cheer":
            return 0, -self._hop(now, 0.5, 10)                    # 连续小跳
        return 0, 0

    # ---- 像素绘制原语 ----
    @staticmethod
    def _rect(p, x, y, w, h, color):
        p.fillRect(QRect(int(x), int(y), int(w), int(h)), QColor(*color))

    @staticmethod
    def _rrect(p, x, y, w, h, rx, color):
        p.setBrush(QColor(*color))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(x, y, w, h), rx, rx)

    @staticmethod
    def _ellipse(p, x, y, w, h, color):
        p.setBrush(QColor(*color))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(x, y, w, h))

    @staticmethod
    def _ring(p, x, y, w, h, color, width):
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(*color), width))
        p.drawEllipse(QRectF(x, y, w, h))

    @staticmethod
    def _line(p, x1, y1, x2, y2, color, width):
        pen = QPen(QColor(*color), width)
        pen.setCapStyle(Qt.RoundCap)
        p.setBrush(Qt.NoBrush)
        p.setPen(pen)
        p.drawLine(QPoint(int(x1), int(y1)), QPoint(int(x2), int(y2)))

    def _draw_grid(self, p, grid, X, Y):
        body = QColor(*mascot.BODY)
        eye = QColor(*mascot.EYE)
        for ry, row in enumerate(grid):
            for rx, ch in enumerate(row):
                x = X + rx * CELL
                y = Y + ry * CELL
                if ch == "#":
                    p.fillRect(QRect(x, y, CELL, CELL), body)
                elif ch == "e":
                    p.fillRect(QRect(x, y, CELL, CELL), eye)
                elif ch == "c":
                    # 先把眼洞补成身体色，再在上半格画一次加粗笑弧
                    p.fillRect(QRect(x, y, CELL, CELL), body)
                    above = grid[ry - 1][rx] if ry - 1 >= 0 else " "
                    if above != "c":
                        self._draw_sleep_eye(p, x, y, CELL)

    @staticmethod
    def _draw_sleep_eye(p, x0, y0, W):
        """加宽加粗的笑弧闭眼 ︶，纵向跨 2 格。"""
        e = mascot.EYE
        Pet._rect(p, x0, y0 + 3, 3, 3, e)
        Pet._rect(p, x0 + W - 3, y0 + 3, 3, 3, e)
        Pet._rect(p, x0 + 1, y0 + 6, 3, 3, e)
        Pet._rect(p, x0 + W - 4, y0 + 6, 3, 3, e)
        Pet._rect(p, x0 + 1, y0 + 9, W - 2, 3, e)

    # ---- 配饰 ----
    def _draw_headphones(self, p, X, Y):
        # 头带：沿上弧盖一串重叠实心圆，连成一条连续圆润的弧形头带，
        # 两端正好落在左右耳罩顶部
        cx, cy = X + 8 * CELL, Y
        rx, ry = 6 * CELL, 3 * CELL
        R = 3
        for i in range(19):
            t = math.pi + i * math.pi / 18
            px = cx + rx * math.cos(t)
            py = cy + ry * math.sin(t)
            self._ellipse(p, px - R, py - R, 2 * R, 2 * R, HEADPHONE)
        # 左右耳罩：贴在头部左右两侧
        for x0 in (X + 1 * CELL, X + 13 * CELL):
            self._rrect(p, x0, Y, 2 * CELL, 4 * CELL, 4, HEADPHONE)
            self._rrect(p, x0 + 3, Y + 4, 2 * CELL - 6, 4 * CELL - 7, 3, HEADPHONE_HI)

    def _draw_detective(self, p, X, Y):
        """上网/搜索状态：猎鹿侦探帽 + 手持放大镜。"""
        # —— 侦探帽（按 HAT_GRID 像素网格画）——
        # 帽檐(第3行)坐在头顶 y=Y；帽冠在上方；第4行(下扣)在 y=Y+CELL
        for i, row in enumerate(HAT_GRID):
            ry = Y - (3 - i) * CELL if i < 4 else Y + CELL
            for c, ch in enumerate(row):
                if ch == "#":
                    self._rect(p, X + (2 + c) * CELL, ry, CELL, CELL, HAT)
                elif ch == "b":
                    self._rect(p, X + (2 + c) * CELL, ry, CELL, CELL, HAT_BAND)
        # —— 放大镜：身前右侧，镜片 + 斜手柄 ——
        lcx, lcy = X + 12 * CELL, Y + 6 * CELL
        lr = int(1.5 * CELL)
        # 手柄先画（从镜片右下斜向下伸到身体边缘）
        self._line(p, lcx + lr * 0.5, lcy + lr * 0.5,
                   lcx + lr * 0.5 + 2 * CELL, lcy + lr * 0.5 + 2 * CELL, HANDLE, 4)
        # 镜片：玻璃底 + 深色框 + 一点高光
        self._ellipse(p, lcx - lr, lcy - lr, 2 * lr, 2 * lr, LENS_GLASS)
        self._ring(p, lcx - lr, lcy - lr, 2 * lr, 2 * lr, LENS_RIM, 3)
        self._rect(p, lcx - lr * 0.5, lcy - lr * 0.6, 3, 3, (255, 255, 255))

    def _draw_controller(self, p, X, Y, now):
        cx = X + 8 * CELL
        cy = Y + 8 * CELL - 1
        w, h = 6 * CELL, 2 * CELL + 1
        x0, y0 = cx - w // 2, cy - h // 2
        self._rrect(p, x0, y0, w, h, 5, PAD_BODY)
        # 左侧十字键
        cxL = x0 + CELL + 2
        self._rect(p, cxL - 1, cy - 3, 3, 7, PAD_DARK)
        self._rect(p, cxL - 3, cy - 1, 7, 3, PAD_DARK)
        # 右侧两个按键：交替亮起，像在猛按
        beat = math.sin(now * 10)
        a_col = BTN_A if beat > 0 else (130, 46, 46)      # A 亮 -> 暗
        b_col = BTN_B if beat <= 0 else (46, 100, 130)    # B 与 A 反相
        self._ellipse(p, x0 + w - 2 * CELL - 1, cy - 4, CELL + 1, 4, a_col)
        self._ellipse(p, x0 + w - 3 * CELL + 1, cy + 1, CELL + 1, 4, b_col)

    def _draw_note(self, p, X, Y, now):
        bob = round(2 * math.sin(now * 5))
        fx = X + 11 * CELL
        fy = Y - 10 + bob
        # 大音符 ♪
        self._ellipse(p, fx, fy + 6, 5, 4, NOTE)
        self._rect(p, fx + 4, fy, 2, 9, NOTE)
        self._rect(p, fx + 5, fy, 3, 3, NOTE)
        # 小音符 ♫
        self._ellipse(p, fx + 8, fy + 8, 4, 3, NOTE2)
        self._rect(p, fx + 11, fy + 3, 2, 7, NOTE2)

    def _draw_zzz(self, p, X, Y, now):
        s = 2   # 每个 Z 的像素边长
        for i in range(3):
            ph = (now * 0.7 + i * 0.6) % 2.0
            yy = int(Y - 8 - ph * 22)
            xx = X + PET_W - 14 + i * 8
            alpha = int(255 * (1 - ph / 2.0))
            col = (150, 200, 255, alpha)
            # 3x3 的 Z：上横条 / 中间点 / 下横条
            self._rect(p, xx,       yy,       3 * s, s, col)
            self._rect(p, xx + s,   yy + s,   s,     s, col)
            self._rect(p, xx,       yy + 2*s, 3 * s, s, col)

    def _draw_sweat(self, p, X, Y, now):
        for i in range(3):
            ph = (now * 1.6 + i * 0.45) % 1.0
            yy = Y + 2 + ph * 16
            alpha = int(255 * (1 - ph))
            self._rect(p, X + PET_W + 3 + (i % 2) * 3, int(yy), 4, 5, (90, 170, 240, alpha))

    # ---- 点击反应 ----
    def _draw_symbol(self, p, x0, y0, grid, scale, color):
        """按 grid('#'=涂色) 把小符号盖到画布，每格 scale 像素。"""
        for ry, row in enumerate(grid):
            for rx, ch in enumerate(row):
                if ch == "#":
                    self._rect(p, x0 + rx * scale, y0 + ry * scale, scale, scale, color)

    def _draw_react(self, p, X, Y, now):
        r = self.react
        rem = self.react_until - now
        prog = 1.0 - max(0.0, rem) / REACT_DUR
        if r == "heart":
            self._draw_react_heart(p, X, Y, prog)
        elif r == "surprise":
            self._draw_react_bang(p, X, Y, prog)
        elif r == "dizzy":
            self._draw_react_dizzy(p, X, Y, now)
        elif r == "cheer":
            self._draw_react_cheer(p, X, Y, now)

    def _draw_react_heart(self, p, X, Y, prog):
        # 头顶浮起一颗心，越高越淡
        cx = X + PET_W // 2
        yy = Y - 8 - prog * 26
        alpha = int(255 * (1 - prog))
        self._draw_symbol(p, cx - 7, int(yy), HEART_GRID, 2, (*HEART, alpha))

    def _draw_react_bang(self, p, X, Y, prog):
        # 头顶冒 "!"，带点抖动
        shake = round(2 * math.sin(prog * 60))
        cx = X + PET_W // 2 + shake
        yy = Y - 18
        alpha = int(255 * (1 - prog * prog))
        self._draw_symbol(p, cx - 3, int(yy), BANG_GRID, 3, (*BANG, alpha))

    def _draw_wide_eyes(self, p, X, Y):
        # 惊讶圆睁眼：白底 + 深框 + 黑瞳，盖在原本眼睛位置上
        for col in EYE_COLS:
            cx = X + (col + 0.5) * CELL
            cy = Y + (EYE_TOP_ROW + 1) * CELL
            r = CELL * 0.9
            self._ellipse(p, cx - r, cy - r, 2 * r, 2 * r, WHITE)
            self._ring(p, cx - r, cy - r, 2 * r, 2 * r, DARK, 2)
            pr = CELL * 0.35
            self._ellipse(p, cx - pr, cy - pr, 2 * pr, 2 * pr, DARK)

    def _draw_react_dizzy(self, p, X, Y, now):
        # 三颗小星绕着头顶转
        cx = X + PET_W // 2
        cy = Y - 10
        for i in range(3):
            ang = now * 6 + i * (2 * math.pi / 3)
            sx = cx + math.cos(ang) * 13
            sy = cy + math.sin(ang) * 5
            self._draw_symbol(p, int(sx) - 2, int(sy) - 2, STAR_GRID, 1, STAR)

    def _draw_react_cheer(self, p, X, Y, now):
        # 身边几个亮点闪一闪
        pts = (
            (X + PET_W + 4, Y + 2),
            (X - 8, Y + 6),
            (X + PET_W // 2, Y - 8),
            (X + 2, Y + PET_H // 2),
            (X + PET_W - 4, Y + PET_H - 8),
        )
        for i, (px, py) in enumerate(pts):
            ph = (now * 3 + i * 0.6) % 1.0
            if ph < 0.5:
                a = int(255 * math.sin(ph * math.pi))
                self._draw_symbol(p, px - 5, py - 5, STAR_GRID, 2, (*SPARK, a))


def main():
    app = QApplication(sys.argv)
    pet = Pet()
    pet.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
