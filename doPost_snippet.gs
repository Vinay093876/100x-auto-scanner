function doPost(e) {
  try {
    var payload = JSON.parse(e.postData.contents);
    var ss = SpreadsheetApp.getActiveSpreadsheet();

    // (a) Sector_Radar tab: update only when non-empty sectors arrive
    var sectorSheet = ss.getSheetByName("Sector_Radar");
    if (!sectorSheet) {
      sectorSheet = ss.insertSheet("Sector_Radar");
      sectorSheet.appendRow(["Rank", "Sector", "3M RS", "6M RS", "Timestamp"]);
      sectorSheet.getRange(1, 1, 1, 5).setFontWeight("bold");
    }
    var sectors = payload.sectors || [];
    if (sectors.length > 0) {
      sectorSheet.clearContents();
      sectorSheet.appendRow(["Rank", "Sector", "3M RS", "6M RS", "Timestamp"]);
      sectorSheet.getRange(1, 1, 1, 5).setFontWeight("bold");
      for (var i = 0; i < sectors.length; i++) {
        var s = sectors[i];
        sectorSheet.appendRow([i + 1, s.sector, s.rs_3m, s.rs_6m, payload.timestamp]);
      }
    }

    // (a2) Intel_Radar tab: Live Readiness Gate, Macro Flows & Govt/Mega-Trend Themes
    var themes = payload.govt_themes || [];
    var gate = payload.readiness_gate || null;
    var macro = payload.macro_flows || null;
    if (themes.length > 0 || gate || macro) {
      var intel = ss.getSheetByName("Intel_Radar") || ss.insertSheet("Intel_Radar");
      intel.clearContents();
      intel.appendRow(["Category", "Metric / Theme", "Score / Value", "Details", "Timestamp"]);
      intel.getRange(1, 1, 1, 5).setFontWeight("bold");
      if (gate) {
        intel.appendRow(["LIVE GATE", "Status", gate.status || "", "Days: " + (gate.days_tracked || 0) + "/" + (gate.min_days_required || 60) + " | Trades: " + (gate.closed_trades || 0), payload.timestamp]);
        intel.appendRow(["LIVE GATE", "Post-Tax CAGR (%)", gate.post_tax_cagr_pct, "Target >= " + (gate.target_cagr_pct || 30) + "%", payload.timestamp]);
        intel.appendRow(["LIVE GATE", "Max Drawdown (%)", gate.max_drawdown_pct, "Limit < " + (gate.max_allowed_dd_pct || 20) + "%", payload.timestamp]);
      }
      if (macro) {
        intel.appendRow(["MACRO FLOW", "FII/DII Sentiment", macro.sentiment || "", macro.top_headline || "", payload.timestamp]);
      }
      for (var t = 0; t < themes.length; t++) {
        var th = themes[t];
        intel.appendRow(["TREND / GOVT", th.theme || "", th.theme_score || 0, th.sample_headline || "", payload.timestamp]);
      }
    }

    // (b) Bench_Watchlist (26-column exact schema: rows 2-21)
    //     Input cols: A=Ticker(NSE:), B=Company, C=Live Price, D=Rev Growth(dec),
    //                 E=OPM Status, F=Order Book, G=CFO & Debt, H=ROCE(dec),
    //                 I=DMA Trend, J=RS vs Smallcap, K=Volume/VCP,
    //                 L=Promoter/Pledge, M=FII/DII, N=Dilution/Audit, O=Kill-Switch, X=P/E
    //     Formula cols (NEVER overwrite): P-W, Y-Z
    var bw = ss.getSheetByName("Bench_Watchlist");
    if (!bw) {
      return ContentService.createTextOutput(JSON.stringify({ ok: false, error: "Bench_Watchlist missing" }))
        .setMimeType(ContentService.MimeType.JSON);
    }

    var isPresent = function(v) { return v !== undefined && v !== null && v !== ""; };
    var setIfPresent = function(row, col, v) {
      if (isPresent(v)) bw.getRange(row, col).setValue(v);
    };

    // Skip tickers already held/tracked in Scorecard to prevent duplicates (e.g. SYRMA)
    var scorecardSet = {};
    var sc = ss.getSheetByName("Scorecard");
    if (sc) {
      var scVals = sc.getRange(2, 1, 20, 1).getValues();
      for (var sr = 0; sr < scVals.length; sr++) {
        var scSym = String(scVals[sr][0] || "").trim().toUpperCase().replace(/^NSE:/, "");
        if (scSym) scorecardSet[scSym] = true;
      }
    }

    var lastRow = Math.max(25, Math.min(30, bw.getMaxRows()));
    var existing = {};
    var emptyRows = [];
    for (var r = 2; r <= lastRow; r++) {
      var raw = String(bw.getRange(r, 1).getValue() || "").trim().toUpperCase();
      if (raw) {
        var clean = raw.replace(/^NSE:/, "");
        existing[clean] = r;
      } else {
        emptyRows.push(r);
      }
    }

    var candidates = payload.candidates || [];
    var inserted = 0;
    var updated = 0;
    var skippedScorecard = 0;

    for (var c = 0; c < candidates.length; c++) {
      var cand = candidates[c];
      var sym = String(cand.ticker || "").trim().toUpperCase().replace(/^NSE:/, "");
      if (!sym) continue;
      if (scorecardSet[sym]) {
        skippedScorecard++;
        continue;
      }

      var row = existing[sym];
      var isNew = false;
      if (!row) {
        if (emptyRows.length === 0) continue;
        row = emptyRows.shift();
        isNew = true;
        bw.getRange(row, 1).setValue(cand.nse_ticker || ("NSE:" + sym));
        if (isPresent(cand.company)) bw.getRange(row, 2).setValue(cand.company);
      }

      // Auto-refresh price & scanner-computed fundamental/momentum inputs
      setIfPresent(row, 3, cand.price);            // C: Live Price (₹)
      setIfPresent(row, 4, cand.rev_growth_dec);   // D: Rev Growth YoY (decimal)
      setIfPresent(row, 5, cand.opm_status);       // E: OPM Status (High/Mid/Low)
      // F (Order Book): never overwrite manually curated values with blanks
      setIfPresent(row, 7, cand.cfo_debt);         // G: CFO & Debt (Strong/Avg/Weak)
      setIfPresent(row, 8, cand.roce_dec);         // H: ROCE (decimal)
      setIfPresent(row, 9, cand.dma_trend);        // I: DMA Trend (Above Both/Above 200/Below Both)
      setIfPresent(row, 10, cand.rs_vs_smallcap);  // J: RS vs Smallcap (Beat/Inline/Lag)
      setIfPresent(row, 11, cand.volume_vcp);      // K: Volume / VCP (Breakout/Normal/Distribution)
      // L, M, N: NSE filing / governance columns — only update if provided
      setIfPresent(row, 12, cand.promoter_pledge);
      setIfPresent(row, 13, cand.fii_dii);
      setIfPresent(row, 14, cand.dilution_audit);
      if (isNew) {
        bw.getRange(row, 15).setValue(isPresent(cand.kill_switch) ? cand.kill_switch : "No");
      }
      setIfPresent(row, 24, cand.pe_ratio);        // X: P/E Ratio

      if (isNew) {
        existing[sym] = row;
        inserted++;
      } else {
        updated++;
      }
    }

    return ContentService.createTextOutput(JSON.stringify({ ok: true, inserted: inserted, updated: updated }))
      .setMimeType(ContentService.MimeType.JSON);
  } catch (err) {
    return ContentService.createTextOutput(JSON.stringify({ ok: false, error: String(err) }))
      .setMimeType(ContentService.MimeType.JSON);
  }
}