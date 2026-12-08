"""Block order: figures must stay on their own page, not at the book's end."""

from __future__ import annotations

from backend.services.document import ordered_blocks_by_page, renumber_block_order


class Blk:
    """Minimal stand-in for DocumentBlock (only the fields order logic reads)."""

    def __init__(self, bid: int, block_type: str, page: int | None, order: int) -> None:
        self.id = bid
        self.block_type = block_type
        self.page_number = page
        self.order_index = order


class FakeDB:
    def __init__(self, blocks: list[Blk]) -> None:
        self.blocks = blocks
        self.flushes = 0

    def scalars(self, _stmt):
        blocks = self.blocks

        class _Result:
            def all(self):
                return list(blocks)

        return _Result()

    def flush(self) -> None:
        self.flushes += 1


def test_figures_move_onto_their_page() -> None:
    # DocLayout behaviour: figures appended past every body block.
    blocks = [
        Blk(1, "paragraph", 1, 0),
        Blk(2, "paragraph", 1, 1),
        Blk(3, "paragraph", 2, 2),
        Blk(4, "image", 1, 100),
        Blk(5, "image", 2, 101),
    ]
    ordered = ordered_blocks_by_page(blocks)
    assert [b.id for b in ordered] == [1, 2, 4, 3, 5]


def test_text_relative_order_is_preserved() -> None:
    blocks = [
        Blk(1, "paragraph", 3, 0),
        Blk(2, "heading", 3, 1),
        Blk(3, "table", 4, 2),
        Blk(4, "paragraph", 4, 3),
        Blk(5, "image", 3, 90),
    ]
    ordered = ordered_blocks_by_page(blocks)
    text_ids = [b.id for b in ordered if b.block_type != "image"]
    assert text_ids == [1, 2, 3, 4]
    assert [b.id for b in ordered][:3] == [1, 2, 5]


def test_block_without_page_keeps_previous_position() -> None:
    blocks = [
        Blk(1, "paragraph", 1, 0),
        Blk(2, "image", None, 50),
        Blk(3, "paragraph", 2, 1),
    ]
    ordered = ordered_blocks_by_page(blocks)
    assert [b.id for b in ordered] == [1, 2, 3]


def test_renumber_is_dense_idempotent_and_flushes() -> None:
    blocks = [
        Blk(1, "paragraph", 1, 0),
        Blk(2, "paragraph", 2, 1),
        Blk(3, "image", 1, 100),
    ]
    db = FakeDB(blocks)
    first = renumber_block_order(db, book_id=None)  # type: ignore[arg-type]
    assert first == {"blocks": 3, "changed": 2}
    assert [b.order_index for b in ordered_blocks_by_page(blocks)] == [0, 1, 2]
    assert db.flushes == 1

    second = renumber_block_order(db, book_id=None)  # type: ignore[arg-type]
    assert second == {"blocks": 3, "changed": 0}


def test_empty_book_is_a_noop() -> None:
    db = FakeDB([])
    assert renumber_block_order(db, book_id=None) == {"blocks": 0, "changed": 0}  # type: ignore[arg-type]
    assert db.flushes == 0
