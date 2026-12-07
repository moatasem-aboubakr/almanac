import { Link } from "react-router";

import type { SkippedSku } from "../../api/types";
import { Notice } from "../../components/Feedback";
import { formatInteger, formatWeekEnd, formatWeeks, plural } from "../../lib/format";

/** A forecast whose sales end more than this many weeks before today is flagged as out of date (the same
 * threshold as the server's STALE_FORECAST_WEEKS in services/insights.py). */
export const STALE_AFTER_WEEKS = 8;

/** Warns when the forecast starts from sales that ended long ago: its first weeks are already over, so the
 * orders net stock against demand for weeks that have passed. */
export function StaleForecastNotice({
  weeks,
  dataEnd,
  base,
  canUpload,
  demoData,
}: {
  weeks: number | null;
  dataEnd: string | null;
  base: string;
  canUpload: boolean;
  demoData: boolean;
}) {
  if (demoData) {
    return (
      <Notice tone="info" title="Demo data">
        <p>
          These forecasts come from the 2011 demo dataset, so their dates are historical and stock figures are
          made up for the demo. <Link to={`${base}/data`}>Upload your own sales</Link> to plan real orders.
        </p>
      </Notice>
    );
  }
  if (weeks === null || weeks <= STALE_AFTER_WEEKS) return null;
  return (
    <Notice tone="warning" title="This forecast is out of date">
      <p>
        It was made from sales through {formatWeekEnd(dataEnd)}, {formatWeeks(weeks)} ago. Its first weeks are
        already over, so the order suggestions count demand for weeks that have passed and may be too large.{" "}
        {canUpload ? (
          <>
            <Link to={`${base}/data`}>Upload newer sales</Link> and start a new forecast.
          </>
        ) : (
          "Ask an analyst or admin to upload newer sales and start a new forecast."
        )}
      </p>
    </Notice>
  );
}

const SHOWN = 10;

/** SKUs of the run that got no order suggestion, and why, so the page does not imply every SKU is covered. */
export function SkippedSkusNotice({
  skipped,
  skuHref,
}: {
  skipped: SkippedSku[];
  skuHref: (code: string) => string;
}) {
  if (skipped.length === 0) return null;
  const rest = skipped.length - SHOWN;
  return (
    <Notice tone="warning" title={`${plural(skipped.length, "SKU")} without an order suggestion`}>
      <p>
        The forecast run could not size an order for {skipped.length === 1 ? "this SKU" : "these SKUs"}, so{" "}
        {skipped.length === 1 ? "it is" : "they are"} not in the list below:
      </p>
      <ul className="list-bullets">
        {skipped.slice(0, SHOWN).map((item) => (
          <li key={item.sku}>
            <Link to={skuHref(item.sku)}>{item.sku}</Link>: {item.reason}
          </li>
        ))}
      </ul>
      {rest > 0 ? <p>And {formatInteger(rest)} more.</p> : null}
    </Notice>
  );
}
