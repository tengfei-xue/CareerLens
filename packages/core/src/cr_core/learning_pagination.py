"""Bounded pagination metadata shared by learning discovery responses."""

from cr_core.learning_discovery import LearningDiscoveryError

DEFAULT_PAGE_SIZE = 8
MAX_PAGE_SIZE = 8


def paginate_learning_items(items: list[dict], *, page: int = 1, page_size: int = 8):
    if (
        type(page) is not int
        or type(page_size) is not int
        or not 1 <= page <= 10000
        or not 1 <= page_size <= MAX_PAGE_SIZE
    ):
        raise LearningDiscoveryError("learning_page_invalid")
    total = len(items)
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, total_pages)
    start = (page - 1) * page_size
    return items[start : start + page_size], {
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": total_pages,
    }
