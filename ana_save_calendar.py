
import asyncio
import csv
import re

from datetime import date, timedelta
from pathlib import Path

from playwright.async_api import async_playwright
from ana_logger import logger


# ==========================================
# 基本設定
# ==========================================

BASE_DIR = Path(__file__).resolve().parent

PROFILE_DIR = (
    Path.home() / "ana_automation_profile"
)

OUTPUT_FILE = (
    BASE_DIR / "ana_roundtrip_candidates.csv"
)


# 希望する往路・復路出発日の差
MIN_DAYS = 4
MAX_DAYS = 5


# ==========================================
# 空席カレンダーの日付を取得
# ==========================================

async def extract_calendar(page):

    """ANAのDOMから空席表示のある往路・復路の日付レコードを抽出する。

    引数:
        page: 空席カレンダーのページ。
    戻り値:
        outboundとreturnの一覧を持つ辞書。
    """
    results = await page.evaluate(
        r"""() => {

            const result = {
                outbound: [],
                return: [],
                unknown: [],
                diagnostics: {outbound: [], return: [], unknown: []}
            };

            let currentRoute = null;

            // 画面上の要素を表示順に調べる
            const elements = document.querySelectorAll(
                "body *"
            );

            for (const element of elements) {

                const text = (
                    element.textContent || ""
                ).trim();

                // 往路・復路の見出しを検出
                // 子要素が同じ見出しを持つ場合、
                // 親要素は見出しとして扱わない。

                if (text === "往路" || text === "復路") {

                    const childHasSameText =
                        Array.from(element.children).some(
                            child =>
                                (child.textContent || "").trim()
                                === text
                        );

                    if (!childHasSameText) {
                        currentRoute = (
                            text === "往路"
                            ? "outbound"
                            : "return"
                        );
                    }
                }

                // 空席日付のセル
                if (
                    !element.matches(
                        "td.flightSelectParent"
                    )
                ) {
                    continue;
                }

                if (
                    element.getClientRects().length === 0
                ) {
                    continue;
                }

                const route = currentRoute || "unknown";
                const label = element.querySelector(".simpleCalendarDateGroup label");
                const match = (label?.textContent || "").match(/(\d{1,2})月(\d{1,2})日/);
                const textValue = (element.innerText || "").trim();
                const radio = element.querySelector('input[type="radio"]');
                let state = "unknown";
                if (match && textValue.includes("空席あり") && radio && !radio.disabled) {
                    state = "available";
                    result[route].push({month:Number(match[1]), day:Number(match[2])});
                } else if (match && /空席なし|空席がありません|空席はありません|満席/.test(textValue)
                           && !textValue.includes("空席あり")) {
                    state = "unavailable";
                }
                result.diagnostics[route].push({
                    month: match ? Number(match[1]) : null,
                    day: match ? Number(match[2]) : null,
                    state
                });
            }

            return result;
        }"""
    )

    for route, cells in results["diagnostics"].items():
        counts = {state: sum(c["state"] == state for c in cells)
                  for state in ("available", "unavailable", "unknown")}
        logger.info("カレンダー %s: %s", route, counts)
    return results


def calendar_status(result, route):
    """空欄・未識別セルを空席なしとみなさない。"""
    diagnostics = result.get("diagnostics", {})
    cells = diagnostics.get(route, [])
    if not cells or diagnostics.get("unknown"):
        return "unknown"
    days = {(c["month"], c["day"]) for c in cells if c["month"] is not None and c["day"] is not None}
    if len(days) != 7 or any(cell["state"] == "unknown" for cell in cells):
        return "partial" if result.get(route) else "unknown"
    if result.get(route):
        return "available"
    # 既存の前後3日比較の全7日を確認できた場合だけ空席なし。
    if len(days) == 7 and all(c["state"] == "unavailable" for c in cells):
        return "no_availability"
    return "unknown"


# ==========================================
# 日付をPython形式へ変換
# ==========================================

def convert_dates(records, reference_date=None):
    """手動版も固定年を使わず、基準日に近い日付に変換する。"""
    from ana_multi_notify import convert_dates as resolve_dates
    if reference_date is None:
        reference_date = date.today() + timedelta(days=60)
    return resolve_dates(records, reference_date)


# ==========================================
# 空席日付を表示
# ==========================================

def show_dates(title, dates):

    """往路・復路の空席日一覧をコンソールに表示する。

    引数:
        title: 見出し。dates: 表示する日付一覧。
    戻り値:
        なし。
    """
    print()
    print(f"===== {title} =====")

    if not dates:
        print("取得できませんでした。")
        return

    for item in dates:
        print(item.isoformat())

    print(f"取得件数：{len(dates)}件")


# ==========================================
# 4～5日差の組み合わせを抽出
# ==========================================

def find_roundtrip_candidates(
    outbound_dates,
    return_dates
):

    """往路と復路の日付差を比較し、希望日数の往復候補を抽出する。

    引数:
        outbound_dates: 往路候補。return_dates: 復路候補。
    戻り値:
        条件に一致する日程辞書の一覧。
    """
    candidates = []

    for outbound in outbound_dates:

        for inbound in return_dates:

            days = (
                inbound - outbound
            ).days

            if MIN_DAYS <= days <= MAX_DAYS:

                candidates.append({
                    "往路出発日": outbound.isoformat(),
                    "復路出発日": inbound.isoformat(),
                    "日付差": days,
                    "確認状況": (
                        "カレンダー空席表示のみ・"
                        "便詳細未確認"
                    )
                })

    return candidates


# ==========================================
# CSVへ保存
# ==========================================

def save_candidates(candidates):

    """検索した往復候補をCSVとして保存する。

    引数:
        candidates: 保存対象の候補一覧。
    戻り値:
        なし。
    """
    columns = [
        "往路出発日",
        "復路出発日",
        "日付差",
        "確認状況"
    ]

    with OUTPUT_FILE.open(
        "w",
        newline="",
        encoding="utf-8-sig"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=columns
        )

        writer.writeheader()

        writer.writerows(candidates)

    print()
    print("CSV保存が完了しました。")
    print(f"保存先：{OUTPUT_FILE}")


# ==========================================
# 入力待ち
# ==========================================

async def wait_for_enter(message):

    """画面確認のためEnterキーの入力を非同期で待つ。

    引数:
        message: 入力案内。
    戻り値:
        なし。
    """
    await asyncio.to_thread(
        input,
        message
    )


# ==========================================
# カレンダーが表示されたタブを探す
# ==========================================

async def find_calendar_page(context):

    """ブラウザ内の各タブから空席カレンダーのあるページを探す。

    引数:
        context: ブラウザコンテキスト。
    戻り値:
        該当ページ、なければNone。
    """
    for page in reversed(context.pages):

        if page.is_closed():
            continue

        cells = page.locator(
            "td.flightSelectParent"
        )

        if await cells.count() > 0:
            return page

    return None


# ==========================================
# メイン処理
# ==========================================

async def main():

    """手動で表示した空席カレンダーを抽出・照合するテスト用の入口。

    引数:
        なし。
    戻り値:
        なし。
    """
    print()
    print("===== ANA往復空席候補抽出 =====")
    print()
    print("ANAへの自動検索は行いません。")
    print("ブラウザ操作は手動です。")

    async with async_playwright() as p:

        context = await (
            p.chromium.launch_persistent_context(
                user_data_dir=str(PROFILE_DIR),
                headless=False,
                viewport={
                    "width": 1280,
                    "height": 900
                }
            )
        )

        try:

            print()
            print("ブラウザを開きました。")
            print()
            print(
                "ANAサイトを手動で開き、"
                "特典航空券の空席カレンダーを"
                "表示してください。"
            )

            await wait_for_enter(
                "往路の空席カレンダー表示後にEnter："
            )

            page = await find_calendar_page(
                context
            )

            if page is None:

                print(
                    "空席カレンダーが見つかりません。"
                )
                return

            # ==================================
            # STEP 1：往路の空席日を取得
            # ==================================

            first_result = await extract_calendar(
                page
            )

            reference_date = date.fromisoformat(await asyncio.to_thread(input, "検索基準日（YYYY-MM-DD）："))
            outbound_dates = convert_dates(first_result["outbound"], reference_date)

            show_dates(
                "往路の空席日",
                outbound_dates
            )

            if not outbound_dates:

                print(
                    "往路の日付を取得できませんでした。"
                )
                return

            # ==================================
            # STEP 2：往路を手動選択
            # ==================================

            print()
            print(
                "ANAのブラウザに戻ってください。"
            )
            print(
                "往路の空席日を1つ選択してください。"
            )
            print(
                "復路の空席日が表示されたら、"
                "PowerShellでEnterを押してください。"
            )

            await wait_for_enter(
                "復路カレンダー表示後にEnter："
            )

            # ==================================
            # STEP 3：復路の空席日を取得
            # ==================================

            second_result = await extract_calendar(
                page
            )

            return_dates = convert_dates(
                second_result["return"], reference_date + timedelta(days=4)
            )

            show_dates(
                "復路の空席日",
                return_dates
            )

            if not return_dates:

                print()
                print(
                    "復路の空席日を取得できませんでした。"
                )
                print(
                    "画面の構造を再確認する必要があります。"
                )
                return

            # ==================================
            # STEP 4：選択した往路の日付を確認
            # ==================================

            print()
            print(
                "今回手動で選択した往路日付を"
                "入力してください。"
            )

            selected_text = await asyncio.to_thread(
                input,
                "往路日付（例：2027-01-19）："
            )

            try:

                selected_outbound = date.fromisoformat(
                    selected_text.strip()
                )

            except ValueError:

                print(
                    "日付の入力形式が正しくありません。"
                )
                return

            if selected_outbound not in outbound_dates:

                print(
                    "選択した日付が往路の"
                    "空席候補に含まれていません。"
                )
                return

            # ==================================
            # STEP 5：日付差を照合
            # ==================================

            candidates = find_roundtrip_candidates(
                [selected_outbound],
                return_dates
            )

            print()
            print(
                "===== 往復候補の判定結果 ====="
            )

            if candidates:

                for candidate in candidates:

                    print()
                    print(
                        "候補発見："
                        f"{candidate['往路出発日']}"
                        " → "
                        f"{candidate['復路出発日']}"
                    )

                    print(
                        f"日付差："
                        f"{candidate['日付差']}日"
                    )

            else:

                print(
                    "4～5日差の候補はありません。"
                )

            # ==================================
            # STEP 6：CSV保存
            # ==================================

            save_candidates(candidates)

            print()
            print(
                "※ 空席はカレンダー表示のみ確認済み。"
            )
            print(
                "※ 2名分の予約可否と現地宿泊数は"
                "未確認です。"
            )

            print()
            print("処理が完了しました。")

        finally:

            await context.close()


if __name__ == "__main__":
    asyncio.run(main())
