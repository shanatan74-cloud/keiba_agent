#!/usr/bin/env python3
"""Render a 1-page retro sports-newspaper infographic PDF for Hanuke Ojisan predictions."""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

BROWSER_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)

OJISAN_SVG = """<svg viewBox="0 0 110 110" width="84" height="84" xmlns="http://www.w3.org/2000/svg" aria-label="歯抜けおじさんイラスト">
  <circle cx="55" cy="55" r="52" fill="#FEF3C7" stroke="#DC2626" stroke-width="3"/>
  <!-- Hat / Cap -->
  <path d="M25 40 C26 20, 84 20, 85 40 Z" fill="#334155" stroke="#1C1917" stroke-width="2"/>
  <path d="M22 40 L94 42 C96 44, 92 47, 84 46 L24 44 Z" fill="#1E293B" stroke="#1C1917" stroke-width="1.5"/>
  <!-- Face -->
  <ellipse cx="55" cy="60" rx="26" ry="25" fill="#FDBA74" stroke="#1C1917" stroke-width="2"/>
  <!-- Stubble / Wrinkles -->
  <path d="M35 48 Q42 45 47 48" fill="none" stroke="#78350F" stroke-width="2" stroke-linecap="round"/>
  <path d="M63 48 Q68 45 75 48" fill="none" stroke="#78350F" stroke-width="2" stroke-linecap="round"/>
  <!-- Eyes -->
  <circle cx="43" cy="56" r="2.8" fill="#1C1917"/>
  <circle cx="67" cy="56" r="2.8" fill="#1C1917"/>
  <!-- Nose -->
  <path d="M55 56 Q59 63 53 65" fill="none" stroke="#9A3412" stroke-width="2" stroke-linecap="round"/>
  <!-- Big Laughing Mouth with Missing Teeth -->
  <path d="M40 71 Q55 83 70 71 Z" fill="#991B1B" stroke="#1C1917" stroke-width="2"/>
  <rect x="43" y="71" width="5" height="4" fill="#FFFFFF" stroke="#1C1917" stroke-width="0.8"/>
  <!-- Gap in middle! -->
  <rect x="57" y="71" width="5" height="4" fill="#FFFFFF" stroke="#1C1917" stroke-width="0.8"/>
  <rect x="62" y="71" width="5" height="4" fill="#FFFFFF" stroke="#1C1917" stroke-width="0.8"/>
  <!-- Beard dots -->
  <circle cx="38" cy="74" r="1" fill="#78350F"/>
  <circle cx="42" cy="79" r="1" fill="#78350F"/>
  <circle cx="68" cy="79" r="1" fill="#78350F"/>
  <circle cx="72" cy="74" r="1" fill="#78350F"/>
  <!-- Red Pen Behind Ear -->
  <g transform="translate(80, 44) rotate(28)">
    <rect x="0" y="0" width="5" height="28" rx="2" fill="#DC2626" stroke="#1C1917" stroke-width="1.2"/>
    <polygon points="0,28 5,28 2.5,34" fill="#FEF08A" stroke="#1C1917" stroke-width="1"/>
  </g>
</svg>"""


def _configure_utf8() -> None:
    """Ensure stdout and stderr emit UTF-8 on Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except OSError:
                pass


def _esc(val: Any, default: str = "") -> str:
    text = default if val is None else str(val)
    return html.escape(text.strip(), quote=True)


def _mark_style(mark: str) -> tuple[str, str]:
    """Return (bg_color, label) for racing mark."""
    m = mark.strip()
    if m == "◎":
        return "#DC2626", "本命"
    if m == "○":
        return "#2563EB", "対抗"
    if m == "▲":
        return "#059669", "単穴"
    if m == "☆":
        return "#D97706", "大穴"
    if m == "消":
        return "#1C1917", "消し"
    return "#475569", "印"


def validate_and_summarize(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate ojisan prediction payload and compute wallet/stake totals."""
    if not isinstance(payload, dict):
        raise ValueError("入力JSONのルートはオブジェクトである必要があります。")

    budget = payload.get("wallet_budget", 3000)
    if not isinstance(budget, int) or isinstance(budget, bool) or budget < 100:
        raise ValueError("wallet_budget は 100 以上の整数（円）で指定してください。")

    tickets = payload.get("tickets", [])
    if not isinstance(tickets, list) or len(tickets) == 0:
        raise ValueError("tickets は 1 件以上の買い目リストが必要です。")

    total_stake = 0
    for idx, t in enumerate(tickets, start=1):
        if not isinstance(t, dict):
            raise ValueError(f"tickets[{idx}] はオブジェクトが必要です。")
        stake = t.get("stake")
        if not isinstance(stake, int) or isinstance(stake, bool) or stake <= 0 or stake % 100 != 0:
            raise ValueError(f"tickets[{idx}].stake は 100円単位の正の整数が必要です。")
        total_stake += stake

    remaining_wallet = budget - total_stake
    budget_ok = remaining_wallet >= 0
    if not budget_ok:
        raise ValueError(
            f"買い目合計（{total_stake:,}円）が財布の軍資金（{budget:,}円）を超えています！"
        )

    confidence = payload.get("confidence_meter", 95)
    if not isinstance(confidence, int) or isinstance(confidence, bool):
        confidence = 95
    confidence = max(0, min(100, confidence))

    snack_reserve = payload.get("snack_reserve", remaining_wallet)
    if not isinstance(snack_reserve, int) or isinstance(snack_reserve, bool):
        snack_reserve = remaining_wallet

    return {
        "wallet_budget": budget,
        "total_stake": total_stake,
        "remaining_wallet": remaining_wallet,
        "snack_reserve": snack_reserve,
        "confidence_meter": confidence,
        "budget_ok": budget_ok,
    }


def build_infographic_html(payload: dict[str, Any], summary: dict[str, Any]) -> str:
    """Build self-contained A4 portrait retro sports-newspaper HTML infographic."""
    race_title = _esc(payload.get("race_title"), "本日のメインレース")
    race_meta = _esc(payload.get("race_meta"), "開催情報・距離")
    catchphrase = _esc(
        payload.get("catchphrase"),
        "抜けた前歯の数だけ万馬券が近づくんだっぺ！",
    )
    ojisan_mood = _esc(payload.get("ojisan_mood"), "赤ペン全開・穴党モード")
    failure_episode = _esc(
        payload.get("failure_episode"),
        "先週はハナ差4着で電車賃までスッて歩いて帰ったっぺ…でも今日は一発逆転だ！",
    )
    proverb = _esc(
        payload.get("proverb"),
        "「新聞のグリグリ本命より、おっちゃんの抜けた前歯を信じろ！」",
    )
    disclaimer = _esc(
        payload.get("disclaimer"),
        "※本インフォグラフィックはお笑い・エンタメ専用（歯抜けおじさん予測）であり、的中や利益を保証するものではありません。馬券は無理のない範囲で自己責任でお楽しみください。",
    )

    occult_cards_html: list[str] = []
    for item in (payload.get("occult_reasons") or [])[:3]:
        if not isinstance(item, dict):
            continue
        lbl = _esc(item.get("label"), "謎のサイン")
        dtl = _esc(item.get("detail"), "")
        occult_cards_html.append(
            f"""<div class="occult-card">
              <div class="occult-label">★ {lbl}</div>
              <div class="occult-detail">{dtl}</div>
            </div>"""
        )

    picks_rows_html: list[str] = []
    for p in (payload.get("picks") or [])[:6]:
        if not isinstance(p, dict):
            continue
        mark = str(p.get("mark", "△")).strip()
        color, tag = _mark_style(mark)
        h_no = _esc(p.get("horse_no"), "-")
        h_name = _esc(p.get("horse_name"), "不明")
        odds = _esc(p.get("odds"), "未確認")
        reason = _esc(p.get("reason"), "")
        picks_rows_html.append(
            f"""<div class="pick-row {'pick-keshi' if mark == '消' else ''}">
              <div class="pick-stamp" style="background:{color};">{_esc(mark)}</div>
              <div class="pick-horse">
                <div class="pick-head">
                  <span class="pick-no">{h_no}番</span>
                  <span class="pick-name">{h_name}</span>
                  <span class="pick-tag" style="border-color:{color}; color:{color};">{tag}</span>
                  <span class="pick-odds">{odds}</span>
                </div>
                <div class="pick-reason">{reason}</div>
              </div>
            </div>"""
        )

    ticket_rows_html: list[str] = []
    for t in (payload.get("tickets") or [])[:7]:
        if not isinstance(t, dict):
            continue
        t_type = _esc(t.get("type"), "-")
        sel = _esc(t.get("selection"), "-")
        stake = int(t.get("stake", 0))
        dream = _esc(t.get("dream_payout"), "-")
        comment = _esc(t.get("comment"), "-")
        ticket_rows_html.append(
            f"""<tr>
              <td><span class="t-type">{t_type}</span></td>
              <td class="t-sel"><b>{sel}</b></td>
              <td class="num"><b>{stake:,}円</b></td>
              <td class="num dream">{dream}</td>
              <td>{comment}</td>
            </tr>"""
        )

    conf = summary["confidence_meter"]
    wallet = summary["wallet_budget"]
    total_stake = summary["total_stake"]
    rem_wallet = summary["remaining_wallet"]
    snack_res = summary["snack_reserve"]

    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="UTF-8" />
  <title>歯抜けおじさん予測 インフォグラフィック</title>
  <style>
    @page {{
      size: 210mm 297mm;
      margin: 0;
    }}
    html, body, * {{
      box-sizing: border-box;
      -webkit-print-color-adjust: exact;
      print-color-adjust: exact;
    }}
    html, body {{
      margin: 0;
      padding: 0;
      font-family: 'Yu Gothic UI', 'BIZ UDPGothic', 'Meiryo', sans-serif;
      background: #FFFDF5;
      color: #1C1917;
    }}
    .page {{
      width: 210mm;
      height: 297mm;
      overflow: hidden;
      padding: 9mm 10mm 8mm 10mm;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 6px;
      background: #FFFDF5;
      border: 4px double #DC2626;
    }}

    /* Masthead */
    .masthead {{
      background: #1C1917;
      color: #FFFDF5;
      border-bottom: 4px solid #DC2626;
      padding: 7px 12px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      border-radius: 4px;
    }}
    .paper-kicker {{
      display: inline-block;
      background: #DC2626;
      color: #FFFFFF;
      font-size: 10px;
      font-weight: 800;
      padding: 2px 7px;
      border-radius: 3px;
      letter-spacing: 0.06em;
      margin-bottom: 3px;
    }}
    .paper-title {{
      font-size: 21px;
      font-weight: 900;
      margin: 0;
      color: #FEF08A;
      line-height: 1.15;
    }}
    .paper-meta {{
      font-size: 11px;
      color: #E7E5E4;
      margin-top: 2px;
    }}

    /* Hero Speech Bubble */
    .hero-box {{
      display: flex;
      align-items: center;
      gap: 10px;
      background: #FEF3C7;
      border: 2px dashed #D97706;
      border-radius: 8px;
      padding: 6px 11px;
    }}
    .bubble {{
      flex: 1;
      min-width: 0;
    }}
    .bubble-tag {{
      font-size: 10px;
      font-weight: 800;
      color: #B45309;
      margin-bottom: 2px;
    }}
    .bubble-quote {{
      font-size: 15px;
      font-weight: 900;
      color: #991B1B;
      line-height: 1.25;
    }}

    /* KPI Strip */
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 6px;
    }}
    .kpi-card {{
      background: #FFFFFF;
      border: 1.5px solid #D6D3D1;
      border-radius: 6px;
      padding: 5px 8px;
    }}
    .kpi-label {{
      font-size: 9.5px;
      font-weight: 700;
      color: #57534E;
    }}
    .kpi-val {{
      font-size: 14px;
      font-weight: 900;
      color: #1C1917;
      margin-top: 1px;
    }}
    .meter-track {{
      width: 100%;
      height: 7px;
      background: #E7E5E4;
      border-radius: 999px;
      overflow: hidden;
      margin-top: 3px;
    }}
    .meter-fill {{
      height: 100%;
      background: linear-gradient(90deg, #F59E0B, #DC2626);
    }}

    /* Section Headers */
    .sec-title {{
      font-size: 12px;
      font-weight: 900;
      color: #FFFFFF;
      background: #DC2626;
      padding: 3px 9px;
      border-radius: 4px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 5px;
    }}
    .sec-sub {{
      font-size: 10px;
      font-weight: 700;
      color: #FEF08A;
    }}

    /* Occult Grid */
    .occult-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
      gap: 6px;
    }}
    .occult-card {{
      background: #FFFBEB;
      border: 1.5px solid #F59E0B;
      border-radius: 6px;
      padding: 6px 8px;
    }}
    .occult-label {{
      font-size: 11px;
      font-weight: 800;
      color: #B45309;
      margin-bottom: 2px;
    }}
    .occult-detail {{
      font-size: 10.5px;
      line-height: 1.35;
      color: #292524;
    }}

    /* Picks */
    .picks-list {{
      display: flex;
      flex-direction: column;
      gap: 4px;
    }}
    .pick-row {{
      display: flex;
      align-items: center;
      gap: 8px;
      background: #FFFFFF;
      border: 1.5px solid #E7E5E4;
      border-radius: 6px;
      padding: 5px 8px;
    }}
    .pick-row.pick-keshi {{
      background: #FFF1F2;
      border-color: #FECDD3;
    }}
    .pick-stamp {{
      width: 26px;
      height: 26px;
      border-radius: 50%;
      color: #FFFFFF;
      font-size: 14px;
      font-weight: 900;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }}
    .pick-horse {{
      flex: 1;
      min-width: 0;
    }}
    .pick-head {{
      display: flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }}
    .pick-no {{
      background: #1C1917;
      color: #FEF08A;
      font-size: 10.5px;
      font-weight: 800;
      padding: 1px 6px;
      border-radius: 3px;
    }}
    .pick-name {{
      font-size: 12.5px;
      font-weight: 900;
      color: #1C1917;
    }}
    .pick-tag {{
      font-size: 9.5px;
      font-weight: 800;
      border: 1px solid;
      padding: 0 5px;
      border-radius: 3px;
    }}
    .pick-odds {{
      font-size: 10.5px;
      font-weight: 700;
      color: #57534E;
      margin-left: auto;
    }}
    .pick-reason {{
      font-size: 10.5px;
      color: #292524;
      line-height: 1.32;
      margin-top: 2px;
    }}

    /* Bottom Split: Tickets + Failure Column */
    .bottom-grid {{
      display: grid;
      grid-template-columns: 1.35fr 1fr;
      gap: 8px;
      align-items: stretch;
    }}
    table.t-table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 10px;
      background: #FFFFFF;
    }}
    table.t-table th {{
      background: #1C1917;
      color: #FEF08A;
      text-align: left;
      padding: 4px 5px;
      border: 1px solid #44403C;
      white-space: nowrap;
    }}
    table.t-table td {{
      padding: 4px 5px;
      border: 1px solid #D6D3D1;
      vertical-align: middle;
      line-height: 1.28;
    }}
    .t-type {{
      background: #FEE2E2;
      color: #991B1B;
      font-weight: 800;
      padding: 1px 4px;
      border-radius: 3px;
      white-space: nowrap;
    }}
    .t-sel {{
      white-space: nowrap;
    }}
    .num {{
      text-align: right;
      white-space: nowrap;
      font-variant-numeric: tabular-nums;
    }}
    .dream {{
      color: #B45309;
      font-weight: 800;
    }}

    .column-box {{
      background: #F5F5F4;
      border: 1.5px solid #78716C;
      border-radius: 6px;
      padding: 7px 9px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 5px;
    }}
    .col-title {{
      font-size: 11px;
      font-weight: 900;
      color: #1C1917;
      border-bottom: 1px dashed #78716C;
      padding-bottom: 2px;
      margin-bottom: 3px;
    }}
    .col-text {{
      font-size: 10.5px;
      line-height: 1.35;
      color: #292524;
    }}
    .proverb-box {{
      background: #1C1917;
      color: #FEF08A;
      border-radius: 5px;
      padding: 5px 8px;
      font-size: 10.5px;
      font-weight: 800;
      text-align: center;
      line-height: 1.3;
    }}

    /* Footer Disclaimer */
    .footer {{
      border-top: 1.5px solid #D6D3D1;
      padding-top: 4px;
      font-size: 9px;
      color: #57534E;
      line-height: 1.35;
      display: flex;
      justify-content: space-between;
      gap: 8px;
    }}
  </style>
</head>
<body>
  <div class="page">
    <!-- Masthead -->
    <div class="masthead">
      <div>
        <div class="paper-kicker">お笑い・エンタメ専用｜特別予想新聞</div>
        <h1 class="paper-title">歯抜けおじさん予測：{race_title}</h1>
        <div class="paper-meta">{race_meta} ｜ コンディション：{ojisan_mood}</div>
      </div>
      <div style="text-align:right; font-size:10px; color:#FCA5A5; font-weight:800; white-space:nowrap;">
        赤ペン一筋30年<br/>大穴ロマン特報
      </div>
    </div>

    <!-- Mascot + Catchphrase -->
    <div class="hero-box">
      <div style="flex-shrink:0;">{OJISAN_SVG}</div>
      <div class="bubble">
        <div class="bubble-tag">▼ おっちゃんの一言（前歯スースー警報発令中）</div>
        <div class="bubble-quote">「{catchphrase}」</div>
      </div>
    </div>

    <!-- KPI Strip -->
    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">財布の軍資金</div>
        <div class="kpi-val">{wallet:,}円</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">馬券投資合計（予算内）</div>
        <div class="kpi-val" style="color:#DC2626;">{total_stake:,}円</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">もつ煮・缶ビール残高</div>
        <div class="kpi-val" style="color:#059669;">{snack_res:,}円（残{rem_wallet:,}円）</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">根拠なき自信度</div>
        <div class="kpi-val" style="color:#B45309;">{conf}%</div>
        <div class="meter-track"><div class="meter-fill" style="width:{conf}%;"></div></div>
      </div>
    </div>

    <!-- Occult Signs -->
    <div>
      <div class="sec-title">
        <span>本日のオカルト＆私情サイン（データ無視！）</span>
        <span class="sec-sub">※専門アナリストには絶対理解できない領域</span>
      </div>
      <div class="occult-grid">
        {"".join(occult_cards_html)}
      </div>
    </div>

    <!-- Red Pen Picks -->
    <div>
      <div class="sec-title">
        <span>赤ペン大穴予想印（実在出走馬）</span>
        <span class="sec-sub">◎本命〜☆夢枠＆ワシが買うと飛ぶ1番人気</span>
      </div>
      <div class="picks-list">
        {"".join(picks_rows_html)}
      </div>
    </div>

    <!-- Tickets + Failure Story -->
    <div class="bottom-grid">
      <div>
        <div class="sec-title">
          <span>夢の逆転・推奨買い目</span>
          <span class="sec-sub">合計 {total_stake:,}円</span>
        </div>
        <table class="t-table">
          <thead>
            <tr>
              <th>券種</th>
              <th>買い目</th>
              <th class="num">投資</th>
              <th class="num">妄想払戻</th>
              <th>おじさんの夢</th>
            </tr>
          </thead>
          <tbody>
            {"".join(ticket_rows_html)}
          </tbody>
        </table>
      </div>

      <div class="column-box">
        <div>
          <div class="col-title">おっちゃんの痛いギャンブル失敗談</div>
          <div class="col-text">{failure_episode}</div>
        </div>
        <div class="proverb-box">{proverb}</div>
      </div>
    </div>

    <!-- Footer Disclaimer -->
    <div class="footer">
      <span>{disclaimer}</span>
      <span style="white-space:nowrap; font-weight:700;">歯抜けおじさん予測 1/1</span>
    </div>
  </div>
</body>
</html>
"""


def _find_browser() -> str:
    for path in BROWSER_CANDIDATES:
        if Path(path).is_file():
            return path
    for name in ("chrome", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    raise FileNotFoundError(
        "PDF描画用の Chrome または Microsoft Edge が見つかりませんでした。"
    )


def _count_pdf_pages(pdf_path: Path) -> int:
    data = pdf_path.read_bytes()
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", data))


def render_pdf_from_html(html_text: str, output_pdf: Path) -> int:
    """Render HTML string to PDF using headless Chrome/Edge and return page count."""
    browser = _find_browser()
    output_pdf.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="ojisan_pdf_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        html_file = tmp_path / "ojisan_infographic.html"
        profile_dir = tmp_path / "browser_profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        html_file.write_text(html_text, encoding="utf-8")

        html_uri = html_file.resolve().as_uri()
        cmd = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-pdf-header-footer",
            f"--user-data-dir={profile_dir}",
            f"--print-to-pdf={output_pdf.resolve()}",
            html_uri,
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode != 0 or not output_pdf.is_file():
            raise RuntimeError(
                f"PDF出力に失敗しました (code={proc.returncode}): {proc.stderr.strip()}"
            )

    return _count_pdf_pages(output_pdf)


def _load_payload(input_json: str | None, use_stdin: bool) -> dict[str, Any]:
    if use_stdin:
        return json.loads(sys.stdin.read())
    assert input_json is not None
    p = Path(input_json)
    raw = p.read_text(encoding="utf-8") if p.is_file() else input_json
    return json.loads(raw)


def main(argv: list[str] | None = None) -> int:
    _configure_utf8()
    parser = argparse.ArgumentParser(
        description="歯抜けおじさん予測・インフォグラフィックPDF生成ツール"
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--input-json", help="入力JSONファイルパス、またはJSON文字列")
    src.add_argument("--stdin", action="store_true", help="標準入力からJSONを読み込む")
    parser.add_argument(
        "--output-pdf",
        required=True,
        help="出力PDFファイルのパス",
    )
    parser.add_argument(
        "--html-only",
        help="指定時、PDFを描画せず生成HTMLを指定パスに書き出す（テスト用）",
    )

    args = parser.parse_args(argv)
    try:
        payload = _load_payload(args.input_json, args.stdin)
        summary = validate_and_summarize(payload)
        html_text = build_infographic_html(payload, summary)

        if args.html_only:
            html_out = Path(args.html_only)
            html_out.parent.mkdir(parents=True, exist_ok=True)
            html_out.write_text(html_text, encoding="utf-8")
            print(
                json.dumps(
                    {
                        "ok": True,
                        "html_path": str(html_out.resolve()),
                        "pages": 0,
                        **summary,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        out_pdf = Path(args.output_pdf)
        pages = render_pdf_from_html(html_text, out_pdf)
        print(
            json.dumps(
                {
                    "ok": True,
                    "pdf_path": str(out_pdf.resolve()),
                    "pages": pages,
                    **summary,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    except (OSError, json.JSONDecodeError, ValueError, RuntimeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
