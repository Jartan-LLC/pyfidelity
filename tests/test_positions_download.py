"""Unit tests for where a positions download is kept, what an empty or damaged one gives, and
what the log says about it.

The browser is a mock that hands out a download whose save_as() writes given bytes. These
tests run offline - no browser, no credentials. Account numbers and amounts are made up.
"""

import asyncio
import logging
import os
import stat
import tempfile
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import ANY, AsyncMock, Mock, call
from urllib.parse import quote

import pytest

from pyfidelity._core.accounts import AsyncAccountModule
from pyfidelity._pages import accounts as accounts_page
from pyfidelity._pages import session
from pyfidelity.exceptions import AccountError, AccountPageChangedError, PageChangedError
from pyfidelity.models.account import Account

pytestmark = [pytest.mark.unit, pytest.mark.accounts, pytest.mark.asyncio]

ACCOUNT = "Z12345678"
OTHER_ACCOUNT = "Z87654321"
HEADER = (
    "Account Number,Account Name,Symbol,Description,Quantity,Last Price,"
    "Last Price Change,Current Value,Today's Gain/Loss Dollar,"
    "Today's Gain/Loss Percent,Total Gain/Loss Dollar,Total Gain/Loss Percent,"
    "Percent Of Account,Cost Basis Total,Average Cost Basis,Type"
)
ADDRESS = "https://digital.fidelity.com/ftgw/positions.csv"

type SaveAs = Callable[[Path], Awaitable[None]]


def core_row(account: str) -> str:
    return f"{account},Individual,FCASH**,HELD IN MONEY MARKET,,,,$62.90,,,,,1.00%,,,Cash"


def positions_file(account: str = ACCOUNT) -> bytes:
    return f"{HEADER}\n{core_row(account)}\n".encode()


def write_as_playwright_does(path: Path, content: bytes) -> None:
    """Write the file with the mode save_as() leaves under the usual umask."""
    path.write_bytes(content)
    path.chmod(0o644)


class FakeDownload:
    """A download that writes `content`, then does what `then` says.

    `saved_to` is the path it was given; `steps` names save_as() and delete() as they are called.
    """

    def __init__(self, content: bytes, then: Callable[[], Awaitable[object]] | None = None) -> None:
        self.url = f"{ADDRESS}?account={ACCOUNT}&key=planted-query#planted-fragment"
        self.suggested_filename = "Portfolio_Positions.csv"
        self.saved_to = Path()
        self.steps: list[str] = []
        self._content = content
        self._then = then

    async def save_as(self, path: Path) -> None:
        self.steps.append("save_as")
        self.saved_to = path
        write_as_playwright_does(path, self._content)
        if self._then:
            await self._then()

    async def delete(self) -> None:
        self.steps.append("delete")


def browser_with(download: FakeDownload) -> Any:
    async def expect_download(start_download: Callable[[], Awaitable[object]]) -> FakeDownload:
        await start_download()
        return download

    browser = Mock(url=session.SUMMARY_URL)
    browser.goto = AsyncMock()
    browser.wait_for_loading = AsyncMock()
    browser.wait_for_selector = AsyncMock()
    browser.click = AsyncMock()
    browser.is_visible = AsyncMock(return_value=True)
    browser.expect_download = AsyncMock(side_effect=expect_download)
    return browser


@pytest.fixture(autouse=True)
def shared_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The system's temporary directory, empty before the test."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def assert_removed(download: FakeDownload, shared_temp: Path) -> None:
    """The file had a directory of its own, and nothing of it is left."""
    assert download.saved_to.parent.parent == shared_temp
    assert list(shared_temp.iterdir()) == []


async def test_two_reads_at_once_each_return_their_own_account():
    both_saved = asyncio.Barrier(2)
    downloads = [
        FakeDownload(positions_file(account), then=both_saved.wait)
        for account in (ACCOUNT, OTHER_ACCOUNT)
    ]

    async with asyncio.timeout(10):
        first, second = await asyncio.gather(
            *(AsyncAccountModule(browser_with(download)).get_positions() for download in downloads)
        )

    assert downloads[0].saved_to.parent != downloads[1].saved_to.parent
    assert list(first) == [ACCOUNT]
    assert list(second) == [OTHER_ACCOUNT]


@pytest.mark.skipif(os.name == "nt", reason="Windows has no owner-only modes")
async def test_only_the_owner_can_open_the_file_when_it_is_read(monkeypatch: pytest.MonkeyPatch):
    modes: list[tuple[int, int]] = []
    read_text = Path.read_text

    def recording_read_text(path: Path, *args: Any, **kwargs: Any) -> str:
        modes.append((stat.S_IMODE(path.stat().st_mode), stat.S_IMODE(path.parent.stat().st_mode)))
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", recording_read_text)

    await AsyncAccountModule(browser_with(FakeDownload(positions_file()))).get_positions()

    assert modes == [(0o600, 0o700)]


async def test_a_good_read_leaves_nothing_behind(shared_temp: Path):
    download = FakeDownload(positions_file())

    assert list(await AsyncAccountModule(browser_with(download)).get_positions()) == [ACCOUNT]

    assert_removed(download, shared_temp)


async def test_playwrights_copy_is_deleted_once_the_file_is_saved():
    download = FakeDownload(positions_file())

    await AsyncAccountModule(browser_with(download)).get_positions()

    assert download.steps == ["save_as", "delete"]


async def test_a_failed_save_leaves_nothing_behind(shared_temp: Path):
    failure = OSError("disk full")
    download = FakeDownload(positions_file(), then=AsyncMock(side_effect=failure))

    with pytest.raises(AccountError) as excinfo:
        await AsyncAccountModule(browser_with(download)).get_positions()

    assert excinfo.value.__cause__ is failure
    assert_removed(download, shared_temp)


async def test_a_failed_read_leaves_nothing_behind(
    shared_temp: Path, monkeypatch: pytest.MonkeyPatch
):
    failure = OSError("read failed")
    monkeypatch.setattr(Path, "read_text", Mock(side_effect=failure))
    download = FakeDownload(positions_file())

    with pytest.raises(AccountError) as excinfo:
        await AsyncAccountModule(browser_with(download)).get_positions()

    assert excinfo.value.__cause__ is failure
    assert_removed(download, shared_temp)


async def test_text_that_is_not_utf_8_leaves_nothing_behind(shared_temp: Path):
    download = FakeDownload(b"\xff\xfe\x00")

    with pytest.raises(AccountError) as excinfo:
        await AsyncAccountModule(browser_with(download)).get_positions()

    assert isinstance(excinfo.value.__cause__, UnicodeDecodeError)
    assert_removed(download, shared_temp)


async def test_a_cancellation_during_the_save_leaves_nothing_behind(shared_temp: Path):
    saving = asyncio.Event()

    async def never_finish() -> None:
        saving.set()
        await asyncio.Event().wait()

    download = FakeDownload(positions_file(), then=never_finish)
    read = asyncio.ensure_future(AsyncAccountModule(browser_with(download)).get_positions())
    async with asyncio.timeout(10):
        await saving.wait()
        assert download.saved_to.exists()
        read.cancel()

        with pytest.raises(asyncio.CancelledError):
            await read

    assert_removed(download, shared_temp)


def account_module(content: bytes) -> AsyncAccountModule:
    """A module that downloads `content`, and lists ACCOUNT without asking a page for it."""
    module = AsyncAccountModule(browser_with(FakeDownload(content)))
    listed = Account(
        account_number=ACCOUNT,
        account_name="Individual",
        total_value=None,
        cash_available_to_withdraw=None,
    )
    module.get_simple_accounts = AsyncMock(return_value=[listed])
    return module


BOM = b"\xef\xbb\xbf"
FOOTER = '"Date downloaded Nov-16-2031 1:23 p.m ET"'
EMPTY = "is empty"
NO_ROWS = "no rows"


@pytest.mark.parametrize("method", ["get_positions", "get_accounts"])
@pytest.mark.parametrize(
    ("content", "message"),
    [
        pytest.param(b"", EMPTY, id="no-bytes"),
        pytest.param(BOM, EMPTY, id="byte-order-mark"),
        pytest.param(BOM + b" \r\n\r\n  ", EMPTY, id="spaces-and-line-endings"),
        pytest.param(HEADER.encode(), NO_ROWS, id="header"),
        pytest.param(BOM + f"{HEADER}\r\n\r\n".encode(), NO_ROWS, id="header-and-line-endings"),
        pytest.param(f"{HEADER}\n  ,,,,\n{',' * 15}\n".encode(), NO_ROWS, id="ignored-rows"),
    ],
)
async def test_a_download_that_holds_nothing_raises(method: str, content: bytes, message: str):
    """It must not read as accounts without holdings. A failed download looks the same, so
    it isn't reported as a changed page."""
    with pytest.raises(AccountError, match=message) as excinfo:
        await getattr(account_module(content), method)()

    assert not isinstance(excinfo.value, PageChangedError)
    assert excinfo.value.__cause__ is None


@pytest.mark.parametrize("method", ["get_positions", "get_accounts"])
@pytest.mark.parametrize("text", [FOOTER, HEADER.replace("Symbol,", "")])
async def test_a_file_without_a_required_column_is_a_changed_page(method: str, text: str):
    with pytest.raises(AccountPageChangedError, match="Symbol"):
        await getattr(account_module(text.encode()), method)()


@pytest.mark.parametrize(
    "row",
    [
        pytest.param(FOOTER, id="footer"),
        pytest.param(core_row("Y12345678"), id="managed"),
        pytest.param(core_row(ACCOUNT).replace("FCASH**", "Pending activity"), id="pending"),
    ],
)
async def test_a_download_whose_rows_are_all_skipped_on_purpose_has_no_positions(row: str):
    content = f"{HEADER}\n{row}\n".encode()

    assert await account_module(content).get_positions() == {}
    (account,) = await account_module(content).get_accounts()
    assert account.positions == []


@pytest.mark.parametrize("method", ["get_positions", "get_accounts"])
@pytest.mark.parametrize("row", [f"{ACCOUNT},Individual,FC", f"{core_row(ACCOUNT)},000.00"])
async def test_a_damaged_row_fails_the_read(method: str, row: str):
    content = f"{HEADER}\n{core_row(ACCOUNT)}\n{row}".encode()

    with pytest.raises(AccountError, match="Line 3"):
        await getattr(account_module(content), method)()


async def test_a_good_download_gives_each_account_its_positions():
    content = BOM + positions_file()

    (position,) = (await account_module(content).get_positions())[ACCOUNT]
    (account,) = await account_module(content).get_accounts()

    assert position.symbol == "FCASH"
    assert account.positions is not None
    assert [p.symbol for p in account.positions] == ["FCASH"]


async def test_every_position_has_the_time_the_file_was_received(monkeypatch: pytest.MonkeyPatch):
    saved_at: list[datetime] = []
    read_at: list[datetime] = []
    read_text = Path.read_text

    async def note_the_save() -> None:
        saved_at.append(datetime.now(UTC))

    def recording_read_text(path: Path, *args: Any, **kwargs: Any) -> str:
        read_at.append(datetime.now(UTC))
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", recording_read_text)
    rows = "\n".join([HEADER, *(core_row(a) for a in [ACCOUNT, ACCOUNT, OTHER_ACCOUNT])])
    download = FakeDownload(rows.encode(), then=note_the_save)

    positions = await AsyncAccountModule(browser_with(download)).get_positions()

    times = [p.downloaded_at for held in positions.values() for p in held]
    assert len(times) == 3
    assert len(set(times)) == 1
    assert times[0].tzinfo is UTC
    assert saved_at[0] <= times[0] <= read_at[0]


PLANTED_ROW = (
    "Z99887766,Planted Nickname,PLNTD,PLANTED DESCRIPTION,"
    '"7,654,301.01","$7,654,302.02","+$7,654,303.03","$7,654,304.04","-$7,654,305.05",'
    '71.7106%,"+$7,654,307.07",71.7108%,71.7109%,"$7,654,310.10","$7,654,311.11",PlantedType'
)
UNREADABLE_ROW = PLANTED_ROW.replace("71.7106%", "PLANTED CELL").replace("71.7109%", "PLANTED")
PLANTED = [
    "Z99887766",
    "Planted",
    "PLNTD",
    "PLANTED",
    "7,654,3",
    "71.71",
]


@pytest.mark.parametrize(
    ("lines", "error"),
    [
        pytest.param([f"{HEADER},Planted Column", f"{PLANTED_ROW},Planted Cell"], None, id="good"),
        pytest.param([PLANTED_ROW, PLANTED_ROW], AccountPageChangedError, id="no-header"),
        pytest.param([HEADER.upper(), PLANTED_ROW], None, id="other-casing"),
        pytest.param([HEADER, UNREADABLE_ROW], None, id="unreadable-cells"),
        pytest.param([HEADER, PLANTED_ROW, "Z99887766,Planted,PLNTD"], AccountError, id="cut-off"),
        pytest.param([HEADER, f"{PLANTED_ROW},Planted"], AccountError, id="misaligned"),
    ],
)
async def test_no_record_holds_the_files_text_or_the_addresss_query(
    lines: list[str], error: type[AccountError] | None, caplog: pytest.LogCaptureFixture
):
    text = "\n".join(lines)
    module = AsyncAccountModule(browser_with(FakeDownload(text.encode())))

    with caplog.at_level(logging.DEBUG, logger="pyfidelity"):
        if error:
            with pytest.raises(error):
                await module.get_positions()
        else:
            assert list(await module.get_positions()) == ["Z99887766"]

    records = [r for r in caplog.records if r.name.startswith("pyfidelity")]
    # What a handler can write: the formatted message and traceback, and the extras.
    logged = "\n".join(logging.Formatter().format(r) + str(r.__dict__) for r in records)
    # "ACCOUNT NUMBER" is the file's casing; the library's own column names may be logged.
    for planted in [*PLANTED, "ACCOUNT NUMBER", "planted-query", "planted-fragment", ACCOUNT]:
        assert planted not in logged

    messages = [r.getMessage() for r in records]
    assert [m for m in messages if m.endswith("url scheme=https, host=digital.fidelity.com")]
    assert [m for m in messages if m.endswith(f"Read {len(text)} characters in {len(lines)} lines")]


async def test_no_record_holds_a_file_carried_in_the_download_address(
    caplog: pytest.LogCaptureFixture,
):
    text = f"{HEADER}\n{PLANTED_ROW}\n"
    download = FakeDownload(text.encode())
    download.url = f"data:text/csv;charset=utf-8,{quote(text)}"

    with caplog.at_level(logging.DEBUG, logger="pyfidelity"):
        await AsyncAccountModule(browser_with(download)).get_positions()

    records = [r for r in caplog.records if r.name.startswith("pyfidelity")]
    logged = "\n".join(logging.Formatter().format(r) + str(r.__dict__) for r in records)
    for planted in PLANTED:
        assert planted not in logged
        assert quote(planted) not in logged
    assert [r for r in records if r.getMessage().endswith("url scheme=data, host=None")]


async def test_one_debug_record_counts_the_rows_and_the_unreadable_cells(
    caplog: pytest.LogCaptureFixture,
):
    lines = [HEADER, UNREADABLE_ROW, PLANTED_ROW.replace("71.7106%", "--"), FOOTER]
    module = AsyncAccountModule(browser_with(FakeDownload("\n".join(lines).encode())))

    with caplog.at_level(logging.DEBUG, logger="pyfidelity"):
        await module.get_positions()

    (record,) = [r for r in caplog.records if "unreadable" in r.getMessage()]
    assert record.levelno == logging.DEBUG
    assert record.getMessage().endswith(
        "positions=2, rows skipped=1, "
        "unreadable cells={'todays_gain_loss_percent': 2, 'percent_of_account': 1}"
    )
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


async def test_the_steps_on_the_page_are_these():
    browser = browser_with(FakeDownload(positions_file()))

    await AsyncAccountModule(browser).get_positions()

    assert browser.mock_calls == [
        call.goto(session.SUMMARY_URL),
        call.wait_for_loading(),
        call.goto(accounts_page.POSITIONS_URL),
        call.wait_for_loading(),
        call.is_visible(accounts_page.AVAILABLE_ACTIONS_BUTTON),
        call.is_visible(accounts_page.KEBAB_DOWNLOAD),
        call.is_visible(accounts_page.KEBAB_TRIGGER),
        call.wait_for_selector(accounts_page.AVAILABLE_ACTIONS_BUTTON),
        call.click(accounts_page.AVAILABLE_ACTIONS_BUTTON),
        call.is_visible(accounts_page.DOWNLOAD_MENUITEM),
        call.expect_download(ANY),
        call.wait_for_selector(accounts_page.DOWNLOAD_MENUITEM),
        call.click(accounts_page.DOWNLOAD_MENUITEM),
    ]
