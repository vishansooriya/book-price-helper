function syncVendorPrices() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const booklistSheet = ss.getSheetByName("Booklist");
  const sellersSheet = ss.getSheetByName("Booksellers");
  if (!booklistSheet || !sellersSheet) return;

  // 1. Read Book Titles & Vendor Headers from Booklist
  const bookLastRow = booklistSheet.getLastRow();
  const bookLastCol = booklistSheet.getLastColumn();
  if (bookLastRow < 2 || bookLastCol < 9) return;

  const headers = booklistSheet.getRange(1, 1, 1, bookLastCol).getValues()[0];
  const bookTitles = booklistSheet.getRange(2, 1, bookLastRow - 1, 1).getValues().flat();

  // Map normalized Book Title -> row index (0-based relative to row 2)
  const titleRowMap = {};
  bookTitles.forEach((title, idx) => {
    const key = String(title || "").trim().toLowerCase();
    if (key) titleRowMap[key] = idx;
  });

  // Map Bookseller Header Name -> 1-based column index (Cols I+)
  const sellerColMap = {};
  for (let c = 8; c < headers.length; c++) {
    const name = String(headers[c] || "").trim();
    if (name) sellerColMap[name.toLowerCase()] = c + 1;
  }

  // 2. Read Bookseller Names & Sheet URLs (Col M) from Booksellers tab
  const sellerLastRow = sellersSheet.getLastRow();
  if (sellerLastRow < 2) return;

  const sellerNames = sellersSheet.getRange(2, 1, sellerLastRow - 1, 1).getValues().flat();
  const urlRange = sellersSheet.getRange(2, 13, sellerLastRow - 1, 1); // Column M
  const urlValues = urlRange.getValues();
  const urlRichTexts = urlRange.getRichTextValues();

  // Cache live exchange rates (Currency -> LKR) during this sync run
  const rateCache = { LKR: 1 };

  function getRateToLkr(currencyCode) {
    const code = String(currencyCode || "LKR").trim().toUpperCase();
    if (!code || code === "LKR") return 1;
    if (rateCache[code] !== undefined) return rateCache[code];

    try {
      const res = UrlFetchApp.fetch(
        "https://open.er-api.com/v6/latest/" + encodeURIComponent(code),
        { muteHttpExceptions: true }
      );
      const data = JSON.parse(res.getContentText());
      if (data && data.result === "success" && data.rates && data.rates.LKR) {
        rateCache[code] = Number(data.rates.LKR);
        return rateCache[code];
      }
    } catch (err) {
      Logger.log("FX rate lookup failed for " + code + ": " + err);
    }
    return null;
  }

  // 3. Loop through each vendor sheet, read H2 currency, and sync converted LKR prices
  for (let i = 0; i < sellerNames.length; i++) {
    const sellerName = String(sellerNames[i] || "").trim();
    if (!sellerName) continue;

    const targetCol = sellerColMap[sellerName.toLowerCase()];
    if (!targetCol) continue;

    // Extract URL from either Smart Chip (RichText) or plain text
    let sheetUrl = "";
    const rich = urlRichTexts[i][0];
    if (rich && rich.getLinkUrl()) {
      sheetUrl = rich.getLinkUrl();
    } else {
      sheetUrl = String(urlValues[i][0] || "").trim();
    }
    if (!sheetUrl || !sheetUrl.includes("docs.google.com/spreadsheets")) continue;

    try {
      const vendorSs = SpreadsheetApp.openByUrl(sheetUrl);
      const quoteSheet = vendorSs.getSheetByName("Quote Sheet") || vendorSs.getSheets()[0];
      const vLastRow = quoteSheet.getLastRow();
      if (vLastRow < 2) continue;

      // Read sheet-level currency from H2 (e.g., "USD - United States" -> "USD")
      const rawCurrencyCell = String(quoteSheet.getRange("I2").getValue() || "LKR").trim();
      const currencyCode = (rawCurrencyCell.split(/[\s-]/)[0] || "LKR").toUpperCase();
      const rate = getRateToLkr(currencyCode);

      // Col A: Book Title | Col E: Paperback Price
      const vData = quoteSheet.getRange(2, 1, vLastRow - 1, 5).getValues();
      const outputColValues = booklistSheet
        .getRange(2, targetCol, bookLastRow - 1, 1)
        .getValues();

      for (let r = 0; r < vData.length; r++) {
        const vTitle = String(vData[r][0] || "").trim().toLowerCase();
        if (!vTitle || titleRowMap[vTitle] === undefined) continue;

        const rawPrice = vData[r][4]; // Column E: Paperback Price
        const rowIdx = titleRowMap[vTitle];

        if (rawPrice === "" || rawPrice === null || isNaN(Number(rawPrice))) {
          outputColValues[rowIdx][0] = "";
          continue;
        }

        if (rate !== null) {
          outputColValues[rowIdx][0] = Math.round(Number(rawPrice) * rate * 100) / 100;
        }
      }

      booklistSheet
        .getRange(2, targetCol, bookLastRow - 1, 1)
        .setValues(outputColValues);
    } catch (e) {
      Logger.log("Error syncing vendor '" + sellerName + "': " + e);
    }
  }
}