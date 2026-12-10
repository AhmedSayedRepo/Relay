import type { ReactNode, SVGProps } from "react";

/** Relay mark "Two sources meet": a receipt line and an SMS line converge on one point. */
export function RelayMark({ size = 36 }: { size?: number }) {
  return (
    <svg className="relay-mark" width={size} height={size} viewBox="0 0 108 108" aria-hidden="true" focusable="false">
      <rect x="4" y="4" width="100" height="100" rx="24" fill="#103E46" />
      <g transform="translate(21 21) scale(.66)" fill="none" strokeWidth="12" strokeLinecap="round" strokeLinejoin="round">
        <path d="M14 26h22c10 0 16 6 22 14l8 10" stroke="#F4F6F3" />
        <path d="M14 74h22c10 0 16-6 22-14l8-10" stroke="#EDA06D" />
        <circle cx="78" cy="50" r="12" fill="#35A491" stroke="none" />
      </g>
    </svg>
  );
}

const paths: Record<string, ReactNode> = {
  dashboard: <><rect x="3.5" y="3.5" width="7" height="8" rx="1.5" /><rect x="13.5" y="3.5" width="7" height="5" rx="1.5" /><rect x="13.5" y="11.5" width="7" height="9" rx="1.5" /><rect x="3.5" y="14.5" width="7" height="6" rx="1.5" /></>,
  transactions: <><path d="M4 8h13l-3.5-3.5" /><path d="M20 16H7l3.5 3.5" /></>,
  duplicates: <><rect x="8" y="8" width="12" height="12" rx="2" /><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" /></>,
  review: <><circle cx="12" cy="12" r="8.5" /><path d="m8.5 12.2 2.4 2.4 4.8-5" /></>,
  rejected: <><circle cx="12" cy="12" r="8.5" /><path d="M9 9l6 6" /><path d="M15 9l-6 6" /></>,
  processing: <><path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3" /><path d="M19.5 4.5v4h-4" /></>,
  reports: <><path d="M5 20V10" /><path d="M10 20V4" /><path d="M15 20v-7" /><path d="M20 20V8" /></>,
  devices: <><rect x="6.5" y="2.5" width="11" height="19" rx="2.5" /><path d="M10.5 18.5h3" /></>,
  account: <><circle cx="8.5" cy="12" r="4" /><path d="M12.5 12H21v3" /><path d="M17.5 12v2.5" /></>,
  help: <><circle cx="12" cy="12" r="8.5" /><path d="M9.6 9.4a2.5 2.5 0 0 1 4.8.9c0 1.7-2.4 2.1-2.4 3.7" /><path d="M12 17h.01" /></>,
  emailSettings: <><rect x="3.5" y="5.5" width="17" height="13" rx="2" /><path d="m4 7 8 6 8-6" /></>,
  bankSms: <><path d="M4.5 5.5h15a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H10l-4.5 3.5V16.5h-1a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1Z" /><path d="M8 10h8" /><path d="M8 13h5" /></>,
  audit: <><path d="M7 3.5h7.5L19 8v11.5a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1Z" /><path d="M14 3.5V8h5" /><path d="m9 14 2 2 4-4" /></>,
  menu: <><path d="M4 7h16" /><path d="M4 12h16" /><path d="M4 17h16" /></>,
  close: <><path d="m6 6 12 12" /><path d="M18 6 6 18" /></>,
  copy: <><rect x="8.5" y="8.5" width="11" height="11" rx="2" /><path d="M15.5 8.5V6.5a2 2 0 0 0-2-2h-7a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h2" /></>,
  calendar: <><rect x="4" y="5.5" width="16" height="14" rx="2.5" /><path d="M4 10h16" /><path d="M8.5 3.5v4M15.5 3.5v4" /></>,
  download: <><path d="M12 4v11" /><path d="m7.5 10.5 4.5 4.5 4.5-4.5" /><path d="M5 19.5h14" /></>,
  plus: <><path d="M12 5v14" /><path d="M5 12h14" /></>,
  edit: <><path d="M4 20h4L18.5 9.5a2.1 2.1 0 0 0-3-3L5 17v3Z" /><path d="m13.5 8.5 3 3" /></>,
  link: <><rect x="6.5" y="2.5" width="11" height="19" rx="2.5" /><path d="M9.5 9.5h5v5h-5z" /></>,
  back: <><path d="M15 5 8 12l7 7" /></>,
  sun: <><circle cx="12" cy="12" r="3.8" /><path d="M12 2.8v2.1M12 19.1v2.1M2.8 12h2.1M19.1 12h2.1M5.5 5.5 7 7M17 17l1.5 1.5M5.5 18.5 7 17M17 7l1.5-1.5" /></>,
  moon: <><path d="M19.5 14.2A7.8 7.8 0 1 1 9.8 4.5a6.2 6.2 0 0 0 9.7 9.7Z" /></>,
  search: <><circle cx="11" cy="11" r="6.5" /><path d="m16 16 4.5 4.5" /></>,
  logout: <><path d="M14.5 4.5H18a1.5 1.5 0 0 1 1.5 1.5v12a1.5 1.5 0 0 1-1.5 1.5h-3.5" /><path d="M10 8l-4 4 4 4" /><path d="M6 12h10" /></>,
  chevron: <><path d="m7 10 5 5 5-5" /></>,
  company: <><path d="M4 20.5V5.5l8-2.5v17.5" /><path d="M12 8.5l8 2.5v9.5" /><path d="M2.5 20.5h19" /><path d="M7 8h2M7 11.5h2M7 15h2M15 13.5h2M15 17h2" /></>,
  branch: <><path d="M3.5 9 5 4.5h14L20.5 9" /><path d="M4.5 9v10.5h15V9" /><path d="M3.5 9h17" /><path d="M10 19.5v-5h4v5" /></>,
  check: <><path d="m5 12.5 4.5 4.5L19 7.5" /></>,
  filter: <><path d="M4 7h10M18 7h2M4 17h4M12 17h8" /><circle cx="16" cy="7" r="2" /><circle cx="10" cy="17" r="2" /></>,
  range: <><rect x="3.5" y="5.5" width="17" height="14" rx="2.5" /><path d="M3.5 10h17" /><path d="M7.5 15h9M9.5 13l-2 2 2 2M14.5 13l2 2-2 2" /></>,
  users: <><circle cx="9" cy="8.5" r="3.5" /><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6" /><path d="M16 5.5a3.5 3.5 0 0 1 0 6.5" /><path d="M18 14.3c1.8.8 3 2.6 3 4.7" /></>,
};

export type IconName = keyof typeof paths;

export function Icon({ name, size = 20, ...rest }: { name: IconName; size?: number } & SVGProps<SVGSVGElement>) {
  return (
    <svg className={"icon icon-" + name} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false" {...rest}>
      {paths[name]}
    </svg>
  );
}
