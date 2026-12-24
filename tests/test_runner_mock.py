"""Integration tests for scan/apply logic against a local mock HTML fixture."""

from pathlib import Path

from playwright.sync_api import sync_playwright

from fb_list_optout.runner import apply_optout, probe_page, scan_advertisers
from fb_list_optout.state import OptOutState

MOCK_HTML = """<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>Mock Accounts Center</title></head>
<body>
  <main id="app">
    <h1>Advertisers using your activity or information</h1>
    <div id="list-view">
      <div role="listitem" data-advertiser-name="EnabledBrand" onclick="openDetail('EnabledBrand')">EnabledBrand</div>
      <div role="listitem" data-advertiser-name="LeafFilter Gutter Protection" onclick="openDetail('LeafFilter Gutter Protection')">LeafFilter Gutter Protection</div>
      <div role="listitem" data-advertiser-name="NoListBrand" onclick="openDetail('NoListBrand')">NoListBrand</div>
    </div>
    <div id="detail-view" style="display:none;"></div>
  </main>
  <script>
    const state = {
      'EnabledBrand': { hasList: true, allowed: true },
      'LeafFilter Gutter Protection': { hasList: true, allowed: false },
      'NoListBrand': { hasList: false, allowed: false },
    };
    let current = null;

    function openDetail(name) {
      current = name;
      document.getElementById('list-view').style.display = 'none';
      const detail = document.getElementById('detail-view');
      detail.style.display = 'block';
      const info = state[name];
      if (!info.hasList) {
        detail.innerHTML = `<h2>${name}</h2><p>General ad info only.</p><button onclick="goBack()">Back</button>`;
        return;
      }
      detail.innerHTML = `<h2>${name}</h2><button onclick="openListUsage()">List usage</button><button onclick="goBack()">Back</button>`;
    }

    function openListUsage() {
      const info = state[current];
      const detail = document.getElementById('detail-view');
      const statusText = info.allowed
        ? 'This advertiser is using a list to show you ads.'
        : 'No advertisers are using this list on Meta technologies to show you ads.';
      const disabledAttr = info.allowed ? '' : 'disabled';
      detail.innerHTML = `
        <h2>List usage</h2>
        <h3>Showing ads to you using a list</h3>
        <p id="status-msg">${statusText}</p>
        <button id="dont-allow-btn" ${disabledAttr} onclick="toggleOff()">Don't allow</button>
        <button onclick="goBack()">Back</button>
      `;
    }

    function toggleOff() {
      state[current].allowed = false;
      openListUsage();
    }

    function goBack() {
      current = null;
      document.getElementById('detail-view').style.display = 'none';
      document.getElementById('list-view').style.display = 'block';
    }
  </script>
</body>
</html>
"""


def test_scan_dry_run_and_apply(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state = OptOutState()

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page()
            page.set_content(MOCK_HTML)

            info = probe_page(page)
            assert "Advertisers using your activity or information" in info["headings"][0]

            added = scan_advertisers(
                page, state, state_path, max_scrolls=4, scroll_delay=0.0
            )
            assert added == 3

            # Dry-run should not click anything.
            dry = apply_optout(
                page, state, state_path, dry_run=True, min_delay=0.0, max_delay=0.0
            )
            assert dry.dry_run_would_click == 1
            assert dry.already_off == 1
            assert dry.skipped == 1
            assert state.advertisers["EnabledBrand"].status == "pending"

            # Live run should toggle EnabledBrand and confirm off.
            live = apply_optout(
                page, state, state_path, dry_run=False, min_delay=0.0, max_delay=0.0
            )
            assert live.done == 1
            assert state.advertisers["EnabledBrand"].status == "done"
            assert "verified" in state.advertisers["EnabledBrand"].notes
        finally:
            browser.close()


def test_stops_safely_on_checkpoint_text(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state = OptOutState()
    state.upsert_discovered(["EnabledBrand"])

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page()
            page.set_content("<html><body><h1>Security check</h1><p>Please verify you are human</p></body></html>")
            summary = apply_optout(
                page, state, state_path, min_delay=0.0, max_delay=0.0
            )
            assert summary.interrupted is True
            assert summary.processed == 0
        finally:
            browser.close()
