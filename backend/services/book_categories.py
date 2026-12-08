"""Canonical book categories for BookGraph (aligned with TOPC filters)."""

from __future__ import annotations

import re

BOOK_CATEGORIES: tuple[str, ...] = (
    "编程语言",
    "数据结构",
    "操作系统",
    "计算机网络",
    "数据库",
    "系统架构",
    "嵌入式",
    "机器学习",
    "计算机视觉",
    "机器人",
    "开发工具",
    "金融投资",
    "数学",
    "考研政治",
    "个人成长",
    "参考资料",
)

_RULES: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    ("考研政治", (re.compile(r"考研政治|政治一页纸|马原|毛中特|思修|近代史纲要"),)),
    ("数学", (re.compile(r"线代|线性代数|高等数学|概率论|微积分"),)),
    (
        "金融投资",
        (
            re.compile(
                r"投资分析|组合管理|证券|基金|理财|操盘|均线|龙虎榜|小岛经济学|经济学"
            ),
        ),
    ),
    (
        "机器学习",
        (re.compile(r"机器学习|深度学习|神经网络|Machine\s*Learning", re.I),),
    ),
    (
        "计算机视觉",
        (re.compile(r"计算机视觉|Computer\s*Vision|CVAA|Szeliski|图像处理|OpenCV", re.I),),
    ),
    ("机器人", (re.compile(r"Robotics|机器人|机械臂", re.I),)),
    ("嵌入式", (re.compile(r"嵌入式|Embedded|单片机|STM32|RTOS", re.I),)),
    (
        "计算机网络",
        (re.compile(r"计算机网络|TCP|IP\s*网络|套接字|Socket|HTTP|网络编程|通信协议", re.I),),
    ),
    (
        "操作系统",
        (re.compile(r"深入理解计算机系统|操作系统|CSAPP|Linux.*(内核|系统)", re.I),),
    ),
    ("数据结构", (re.compile(r"数据结构|算法导论|Algorithms", re.I),)),
    ("数据库", (re.compile(r"MySQL|PostgreSQL|MongoDB|Redis|数据库|\bSQL\b", re.I),)),
    (
        "系统架构",
        (re.compile(r"系统架构|Nacos|微服务|分布式|传统软件开发|FDE|前线部署", re.I),),
    ),
    ("开发工具", (re.compile(r"Git|Docker|Kubernetes|K8s", re.I),)),
    ("个人成长", (re.compile(r"认知觉醒|自我改变|习惯|心态|成长"),)),
    ("参考资料", (re.compile(r"国民经济行业分类|国家标准|行业分类"),)),
    (
        "编程语言",
        (
            re.compile(
                r"C\+\+|Java|Python|Go语言|Rust|TypeScript|JavaScript|Qt|"
                r"程序设计语言|七周七语言|Primer|设计模式",
                re.I,
            ),
        ),
    ),
)


def infer_book_category(title: str | None) -> str | None:
    t = (title or "").strip()
    if not t:
        return None
    for category, patterns in _RULES:
        if any(p.search(t) for p in patterns):
            return category
    return None


__all__ = ["BOOK_CATEGORIES", "infer_book_category"]
