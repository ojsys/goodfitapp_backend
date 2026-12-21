export type Role = 'Owner' | 'Admin' | 'Organizer' | 'Ride leader';
export type EditableRole = Exclude<Role, 'Owner'>;

export type Perm =
  | 'create'
  | 'approve'
  | 'announce'
  | 'moderate'
  | 'editClub'
  | 'feature'
  | 'data'
  | 'team'
  | 'billing';

export type PermGrid = Record<Perm, Record<EditableRole, boolean>>;

export interface Account {
  id: string;
  name: string;
  initials: string;
  color: string;
  kind: 'business' | 'house';
  plan: 'Pro' | 'Starter' | 'House';
  verified: boolean;
  category: string;
  address: string;
  web: string;
  email: string;
  /** Team member id of the person who signs in to this account. */
  meId: string;
  renewsOn?: string;
  joinedAt: string;
  status: 'active' | 'offboarded';
  offboardedAt?: string;
  offboardReason?: string;
  offboardNote?: string;
  /** Switched to Starter; Pro stays on until renewsOn. */
  planCancels?: boolean;
  planStatus?: string;
}

export interface Club {
  accountId: string;
  name: string;
  activity: string;
  description: string;
  meetingSpot: string;
  announcement: string;
  goalLabel: string;
  goalTarget: number;
  goalCurrent: number;
  members: number;
}

export type EventStatus = 'draft' | 'review' | 'live' | 'scheduled' | 'ended' | 'canceled';
export type PackageId = 'spotlight' | 'boost' | 'partner' | 'house';

export interface EventStats {
  /** Views per day since the feature went live. */
  viewsByDay: number[];
  taps: number;
  rsvps: number;
  /** Null on Starter: show-up rate is a Partner Pro result (the server leaves it out). */
  checkins: number | null;
  /** Dollars this event cost (an included Pro event is a quarter of the month). Null on Starter. */
  cost?: number | null;
  /** Worked out on the server, Partner Pro only. Null on Starter or with no RSVPs yet. */
  costPerRsvp?: number | null;
  hoods: [string, number][];
  interests: [string, number][];
}

export interface AppEvent {
  id: string;
  accountId: string;
  kind: 'club' | 'featured';
  title: string;
  start: string;
  place: string;
  details: string;
  status: EventStatus;
  going: number;
  createdAt: string;
  // Featured
  pkg?: PackageId;
  hoods?: string[];
  interests?: string[];
  featureStart?: string;
  stats?: EventStats;
  // Club rides
  activity?: string;
  leaderId?: string;
  leaderName?: string;
  route?: string;
  distance?: string;
  pace?: string;
  noDrop?: boolean;
  capacity?: number;
  fromSuggestionId?: string;
  /** Set when the review team sends a featured event back for changes. */
  reviewNote?: string;
  /** Set when an event ended early because its partner was offboarded. */
  endedByOffboard?: boolean;
  /** Club events: members who checked in. */
  checkedIn?: number;
}

export interface Suggestion {
  id: string;
  accountId: string;
  memberName: string;
  initials: string;
  color: string;
  history: string;
  title: string;
  start: string;
  place: string;
  route: string;
  note: string;
  status: 'new' | 'approved' | 'declined';
  eventId?: string;
}

export interface TeamMember {
  id: string;
  accountId: string;
  name: string;
  initials: string;
  color: string;
  sub: string;
  role: Role;
  pending?: boolean;
}

export interface Activity {
  id: string;
  accountId: string;
  who: string;
  initials: string;
  color: string;
  text: string;
  at: string;
}

export interface Invoice {
  id: string;
  accountId: string;
  date: string;
  desc: string;
  amount: number;
  status: 'Paid' | 'Upcoming' | 'Not billed' | 'Failed';
  receipt?: string | null;
}

export interface NameFlag {
  id: string;
  accountId: string;
  title: string;
  by: string;
  start: string;
  status: 'open' | 'asked' | 'ok';
}

export interface NotifPrefs {
  review: boolean;
  suggestions: boolean;
  weekly: boolean;
  billing: boolean;
}

/** The signed-in person, as the server sees them. */
export interface Me {
  id: string;
  name: string;
  email: string;
  role: Role;
  perms: Record<Perm, boolean>;
  /** House owners and admins. */
  admin: boolean;
}

/** Lists and settings that come from the server. */
export interface Options {
  neighborhoods: string[];
  interests: string[];
  categories: string[];
  minGroup: number;
  stripe: boolean;
  testBilling: boolean;
  partnerMonthly: number;
  partnerLimit: number;
  prices: Record<string, number>;
  /** The prototype's sample logins (development and demos only). */
  demo: Account[] | null;
}

export interface State {
  version: number;
  me: Me | null;
  options: Options;
  signedIn: boolean;
  accountId: string;
  /** House account only: the partner it's viewing, read-only, for support. */
  viewAs?: string;
  accounts: Account[];
  clubs: Club[];
  events: AppEvent[];
  suggestions: Suggestion[];
  team: TeamMember[];
  perms: Record<string, PermGrid>;
  activity: Activity[];
  invoices: Invoice[];
  flags: NameFlag[];
  notif: Record<string, NotifPrefs>;
}
