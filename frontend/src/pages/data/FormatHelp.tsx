const SALES_FIELDS: [string, string, string][] = [
  ["Date", "date, order_date, invoice_date, timestamp, day, week", "Required"],
  ["SKU", "sku, product, product_id, stock_code, stockcode, item, variant_sku", "Required"],
  ["Quantity", "quantity, qty, units, units_sold", "Required"],
  ["Order ID", "order_id, order, invoice, order_number", "Optional; marks the file as order lines"],
  ["Unit price", "unit_price, price", "Optional"],
  ["Revenue", "revenue, sales, amount", "Optional"],
  ["Stockout flag", "stockout, out_of_stock (true or false), or in_stock", "Optional"],
];

const CATALOG_FIELDS: [string, string][] = [
  ["sku", "Required. Matches the SKU in the sales file."],
  ["name", "Product name shown next to the code."],
  ["unit_cost", "Cost per unit, for order values."],
  ["lead_time_weeks or lead_time_days", "Time from placing an order to receiving it."],
  ["review_period_weeks", "How often you place orders for this SKU."],
  ["service_level", "Share of cycles without running out, 0.5 to 0.999 or 50 to 99.9."],
  ["on_hand, on_order, on_order_eta", "Current stock, units already ordered and when they arrive."],
  ["moq, pack_size", "Minimum order quantity and the multiple orders come in."],
  ["active", "false hides a discontinued SKU."],
];

export function FormatHelp() {
  return (
    <div className="stack">
      <details>
        <summary>Sales file format</summary>
        <div className="stack stack--sm">
          <p className="small muted">
            Column names are matched without regard to case. Use one row per order line, or one row per SKU
            per day or week. An upload replaces stored sales for the dates it covers, so a corrected file can
            be sent again. Cancellations (negative quantities) are netted against the orders they reverse.
          </p>
          <div className="table-wrap">
            <table className="table">
              <caption>Accepted sales columns</caption>
              <thead>
                <tr>
                  <th scope="col">Field</th>
                  <th scope="col">Accepted headers</th>
                  <th scope="col">Needed</th>
                </tr>
              </thead>
              <tbody>
                {SALES_FIELDS.map(([field, headers, needed]) => (
                  <tr key={field}>
                    <th scope="row">{field}</th>
                    <td>
                      <code>{headers}</code>
                    </td>
                    <td>{needed}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <pre className="secret__value small">{`date,sku,quantity,order_id\n2026-03-02,MUG-BLUE,3,10045\n2026-03-02,TEA-TIN,1,10045`}</pre>
        </div>
      </details>
      <details>
        <summary>Catalogue file format</summary>
        <div className="stack stack--sm">
          <p className="small muted">
            One row per SKU. Columns you leave out keep their stored values, so a file with only sku and
            on_hand updates stock without touching costs.
          </p>
          <div className="table-wrap">
            <table className="table">
              <caption>Catalogue columns</caption>
              <thead>
                <tr>
                  <th scope="col">Column</th>
                  <th scope="col">Meaning</th>
                </tr>
              </thead>
              <tbody>
                {CATALOG_FIELDS.map(([column, meaning]) => (
                  <tr key={column}>
                    <th scope="row">
                      <code>{column}</code>
                    </th>
                    <td>{meaning}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </details>
    </div>
  );
}
