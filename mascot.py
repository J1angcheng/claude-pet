"""Claude Code 吉祥物像素图 + 各种动作变换。

基础网格 16 列 × 10 行，每个字符代表一个像素格：
    '#' = 身体（珊瑚橙）
    'e' = 眼睛（纯黑）
    'c' = 闭眼（一条黑色横线）
    ' ' = 空（透明）

所有变换都是纯函数：输入网格 -> 输出新的网格，不改原数据。
"""

# 16x10 的原始吉祥物形象（从原图精确提取）
BASE = [
    "  ############  ",  # 0  头顶
    "  ############  ",  # 1
    "  ##e######e##  ",  # 2  ← 有眼睛（第 4、11 列）
    "  ##e######e##  ",  # 3
    "################",  # 4  身体（最宽的一层）
    "################",  # 5
    "  ############  ",  # 6
    "  ############  ",  # 7
    "   # #    # #   ",  # 8  四条小腿
    "   # #    # #   ",  # 9
]

W, H = 16, 10

BODY = (215, 119, 87)   # 珊瑚橙（与原图完全一致）
EYE = (0, 0, 0)         # 纯黑眼睛


def clone(grid):
    return list(grid)


def set_eyes(grid, ch):
    """把眼睛 'e' 换成指定字符。
    '#' -> 眨眼（眼洞被身体色填上，像闭了一瞬）
    'c' -> 闭眼（画成一条横线，用于睡觉）
    """
    g = clone(grid)
    g[2] = g[2].replace("e", ch)
    g[3] = g[3].replace("e", ch)
    return g


def blink(grid):
    """眨眼一帧：眼睛暂时并进身体色。"""
    return set_eyes(grid, "#")


def sleep_eyes(grid):
    """闭眼（睡觉）：眼睛画成一条横线。"""
    return set_eyes(grid, "c")


def shift_head(grid, dx):
    """把头部（前 4 行）整体左右平移 dx 格，模拟转头看某处。dx ∈ {-1, 0, 1}。"""
    if dx == 0:
        return clone(grid)
    g = clone(grid)
    for i in range(0, 4):
        row = grid[i]
        if dx > 0:        # 朝右转：内容整体右移一格
            g[i] = " " + row[:-1]
        else:             # 朝左转：内容整体左移一格
            g[i] = row[1:] + " "
    return g


def look_vertical(grid, dy):
    """眼睛整体上下平移 dy 格（保持 2 格高，大小不变），模拟往上看/往下看。dy ∈ {-1, 0, 1}。
    dy<0 看上(眼睛上移到 row1-2)，dy>0 看下(下移到 row3-4)。
    会自动找当前眼睛所在列(已和 shift_head 叠加过的左右位置)、在同列上下挪，
    所以左右转头 + 上下看能正确叠加、不错位。需在 shift_head 之后调用。"""
    if dy == 0:
        return clone(grid)
    # 找当前眼睛所在列（shift_head 之后眼睛可能不在原 col 4/11）
    eye_cols = [c for c, ch in enumerate(grid[2]) if ch == "e"]
    if not eye_cols:
        eye_cols = [c for c, ch in enumerate(grid[3]) if ch == "e"]
    g = [list(r) for r in grid]
    # 先把原眼洞(row2,3)里的眼睛并回身体
    for r in (2, 3):
        for c in eye_cols:
            if g[r][c] == "e":
                g[r][c] = "#"
    # 在新位置(整体上下挪 dy 格)重画眼睛，保持 2 格高
    for c in eye_cols:
        for r in (2 + dy, 3 + dy):
            if 0 <= r < H:
                g[r][c] = "e"
    return ["".join(row) for row in g]
