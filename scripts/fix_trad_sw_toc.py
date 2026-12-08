#!/usr/bin/env python3
"""One-shot: clean TOC for 传统软件开发知识总览 and remount by PDF page."""

from __future__ import annotations

import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
if str(root) not in sys.path:
    sys.path.insert(0, str(root))

from sqlalchemy import select, text
from sqlalchemy.orm import joinedload

from backend.core.database import SessionLocal
from backend.models.book import Book
from backend.schemas.toc_guide import TocDraft, TocEntry
from backend.services.toc_guide import apply_toc, save_toc_draft

# (level, title, pdf_page_start, pdf_page_end)
ENTRIES = [
    (1, "课程导读与目录", 1, 1),
    (1, "01 编程语言基础与语言特性", 2, 7),
    (2, "编译型与解释型 / 类型与传参", 2, 4),
    (2, "内存·泛型·闭包·反射·异常", 5, 7),
    (1, "02 面向对象编程 (OOP)", 8, 11),
    (2, "类·封装·继承·多态", 8, 10),
    (2, "SOLID 与设计模式", 11, 11),
    (1, "03 进程与线程", 12, 14),
    (1, "04 并发、同步与异步", 15, 17),
    (1, "05 网络通信基础", 18, 20),
    (1, "06 数据流与 I/O", 21, 22),
    (1, "07 内存与资源管理", 23, 24),
    (1, "08 数据结构与算法在工程中的应用", 25, 32),
    (1, "09 数据库与数据持久化", 33, 34),
    (1, "10 软件工程与代码组织", 35, 37),
    (1, "11 常见工程开发技术", 38, 39),
    (1, "12 进阶语言与编程范式", 40, 42),
    (1, "语言角色定位与概念辨析", 43, 45),
    (1, "实践任务与教学提示", 46, 47),
    (1, "专题：前后端究竟怎样通上话？", 48, 53),
    (1, "专题：共享状态为什么会算错？", 54, 56),
    (1, "专题：同一段二进制的两种读法", 57, 61),
    (1, "专题：TCP/IP 网络编程", 62, 85),
    (1, "Build Your Own X 路线", 86, 100),
    (1, "网络通信实验", 101, 103),
]


def main() -> int:
    db = SessionLocal()
    try:
        bid = db.execute(
            text(
                "select id from books where title ilike :t and deleted_at is null"
            ),
            {"t": "%传统软件开发%"},
        ).scalar()
        if bid is None:
            print("book not found")
            return 1
        book = db.scalar(
            select(Book).options(joinedload(Book.file)).where(Book.id == bid)
        )
        before = db.execute(
            text(
                """
                select count(*) ch,
                       count(*) filter (where page_end is null and level>0) no_end
                from chapters where book_id=:b
                """
            ),
            {"b": bid},
        ).mappings().one()
        print("BEFORE", dict(before))

        draft = TocDraft(
            entries=[
                TocEntry(
                    title=title,
                    level=level,
                    print_page=start,
                    pdf_page_start=start,
                    pdf_page_end=end,
                    anchor_matched=True,
                )
                for level, title, start, end in ENTRIES
            ],
            offset=0,
            status="calibrated",
            meta={
                "max_page": 103,
                "source": "manual_fix_demo",
                "note": "cleaned module TOC for remount demo",
            },
        )
        save_toc_draft(db, book, draft)
        db.commit()

        result = apply_toc(db, bid)
        print("APPLY", result.model_dump())

        after = db.execute(
            text(
                """
                select c.level, c.page_start, c.page_end, left(c.title,40) as title,
                       (select count(*) from document_blocks db
                         where db.book_id=c.book_id
                           and (db.chapter_id=c.id
                                or db.chapter_ids @> to_jsonb(array[c.id::text]))) as blk
                from chapters c
                where c.book_id=:b and c.level>0
                order by c.order_index
                """
            ),
            {"b": bid},
        ).mappings().all()
        print("AFTER chapters", len(after))
        for row in after:
            print(dict(row))

        sample = db.execute(
            text(
                """
                select b.page_number, left(b.content,36) as c,
                       left(ch.title,28) as chapter
                from document_blocks b
                left join chapters ch on ch.id = b.chapter_id
                where b.book_id=:b
                  and b.page_number in (8,12,25,62)
                  and lower(b.block_type) in ('paragraph','heading')
                order by b.page_number, b.order_index
                limit 16
                """
            ),
            {"b": bid},
        ).mappings().all()
        print("SAMPLE")
        for row in sample:
            print(dict(row))

        from backend.tasks.summarize import summarize_book_task

        task = summarize_book_task.delay(str(bid), True, False, True, True, False, False)
        print("summarize queued", task.id)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
