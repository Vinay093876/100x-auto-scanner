function doPost(e) {
  try {
    var payload = JSON.parse(e.postData.contents);
    var ss = SpreadsheetApp.getActiveSpreadsheet();

    // (a) Sector_Radar tab: create/update with incoming sector rankings
    var sectorSheet = ss.getSheetByName("Sector_Radar");
    if (!sectorSheet) {
      sectorSheet = ss.insertSheet("Sector_Radar");
      sectorSheet.appendRow(["Rank", "Sector", "3M RS", "6M RS", "Timestamp"]);
      sectorSheet.getRange(1,1,1,5).setFontWeight("bold");
    }
    var sectors = payload.sectors || [];
    if (sectors.length > 0) {
      sectorSheet.clearContents();
      sectorSheet.appendRow(["Rank", "Sector", "3M RS", "6M RS", "Timestamp"]);
      sectorSheet.getRange(1,1,1,5).setFontWeight("bold");
      for (var i = 0; i < sectors.length; i++) {
        var s = sectors[i];
        sectorSheet.appendRow([i+1, s.sector, s.rs_3m, s.rs_6m, payload.timestamp]);
      }
    }

    // (b) Insert non-duplicate candidates into empty rows of Bench_Watchlist (rows 2-21)
    var bw = ss.getSheetByName("Bench_Watchlist");
    if (!bw) { return ContentService.createTextOutput(JSON.stringify({ok:false,error:"Bench_Watchlist missing"})).setMimeType(ContentService.MimeType.JSON); }
    var valOrEmpty = function(v) { return (v !== undefined && v !== null) ? v : ""; };
    var candidates = payload.candidates || [];
    var existing = {};
    for (var r = 2; r <= 21; r++) {
      var t = bw.getRange(r, 2).getValue(); // Col B ticker
      if (t) existing[String(t).toUpperCase()] = r;
    }
    var emptyRows = [];
    for (var r = 2; r <= 21; r++) {
      if (!bw.getRange(r, 2).getValue()) emptyRows.push(r);
    }
    var inserted = 0;
    for (var c = 0; c < candidates.length && emptyRows.length; c++) {
      var cand = candidates[c];
      var ticker = String(cand.ticker || "").toUpperCase();
      if (!ticker || existing[ticker]) continue;
      var row = emptyRows.shift();
      // A, B, D, E, G, H, L, M, N, O="No", V="No", X
      bw.getRange(row, 1).setValue(valOrEmpty(cand.rank));
      bw.getRange(row, 2).setValue(ticker);
      bw.getRange(row, 4).setValue(valOrEmpty(cand.sector));
      bw.getRange(row, 5).setValue(valOrEmpty(cand.rs_6m));
      bw.getRange(row, 7).setValue(valOrEmpty(cand.revenue_growth));
      bw.getRange(row, 8).setValue(valOrEmpty(cand.roe));
      bw.getRange(row, 12).setValue(valOrEmpty(cand.de));
      bw.getRange(row, 13).setValue(valOrEmpty(cand.peg));
      bw.getRange(row, 14).setValue(valOrEmpty(cand.price));
      bw.getRange(row, 15).setValue("No");
      bw.getRange(row, 22).setValue("No");
      bw.getRange(row, 24).setValue(payload.timestamp);
      existing[ticker] = row;
      inserted++;
    }
    return ContentService.createTextOutput(JSON.stringify({ok:true, inserted:inserted})).setMimeType(ContentService.MimeType.JSON);
  } catch (err) {
    return ContentService.createTextOutput(JSON.stringify({ok:false,error:String(err)})).setMimeType(ContentService.MimeType.JSON);
  }
}