import { Link } from "react-router";

export function Brand({ to = "/" }: { to?: string }) {
  return (
    <Link to={to} className="brand">
      <svg className="brand__mark" viewBox="0 0 32 32" aria-hidden="true">
        <rect className="brand__mark-bg" width="32" height="32" rx="6" />
        <path
          d="M6 22 L12 16 L18 19 L26 9"
          className="brand__mark-line"
          strokeWidth="3"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
      Almanac
    </Link>
  );
}
