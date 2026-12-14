from adbandit.attribution import AttributionBook, ClickOutcome, Impression


def make_book() -> AttributionBook:
    book = AttributionBook(window=30, late_grace=60)
    for i, served in enumerate([0.0, 5.0, 10.0]):
        book.add(Impression(id=i, arm=i, position="left", served_at=served, deadline=served + 30))
    return book


def test_click_inside_window_counts_once():
    book = make_book()
    assert book.click(0, 12.0) is ClickOutcome.COUNTED
    assert book.click(0, 13.0) is ClickOutcome.DUPLICATE


def test_click_after_deadline_is_late_even_before_the_tick():
    book = make_book()
    assert book.click(0, 30.5) is ClickOutcome.LATE


def test_close_due_returns_final_rewards_in_deadline_order():
    book = make_book()
    book.click(1, 20.0)
    closed = book.close_due(36.0)
    assert [imp.id for imp in closed] == [0, 1]
    assert [imp.reward for imp in closed] == [0, 1]
    assert book.pending_count == 1


def test_click_after_close_is_late_then_unknown_after_grace():
    book = make_book()
    book.close_due(31.0)
    assert book.click(0, 40.0) is ClickOutcome.LATE
    book.close_due(95.0)  # impression 0: deadline 30 + grace 60 has passed
    assert book.click(0, 96.0) is ClickOutcome.UNKNOWN


def test_dismissal_is_recorded_once_and_does_not_count_as_a_click():
    book = make_book()
    assert book.dismiss(2, 11.0) is True
    assert book.dismiss(2, 12.0) is False
    assert book.dismiss(99, 12.0) is False
    closed = book.close_due(41.0)
    assert closed[-1].dismissed and closed[-1].reward == 0
