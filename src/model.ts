export type Page =
  | "Overview"
  | "Campaigns"
  | "Recipient Groups"
  | "Sender Accounts"
  | "Templates"
  | "Inbox"
  | "Sending Queue"
  | "Suppression List"
  | "Access"
  | "Settings";
export type Sender = {
  password?: string;
  lastSync?: string | null;
  error?: string;
  signatureHtml?: string;
  signatureCss?: string;
  id: string;
  name: string;
  email: string;
  provider: string;
  host: string;
  port: number;
  imap: string;
  limit: number;
  status: "Ready" | "Paused" | "Not connected";
  sent: number;
};
export type Contact = {
  id: string;
  email: string;
  name: string;
  company: string;
  lastContact?: string;
};
export type Group = {
  id: string;
  name: string;
  description: string;
  contacts: Contact[];
};
export type EmailDesign = {
  format?: "text" | "html";
  html?: string;
  css?: string;
  accent?: string;
  background?: string;
  radius?: number;
  templateId?: string;
};
export type Step = EmailDesign & {
  subject: string;
  body: string;
  delay: number;
};
export type Campaign = {
  hourly?: { hour: number; sent: number; replies: number }[];
  id: string;
  name: string;
  status:
    "Draft" | "Scheduled" | "Running" | "Paused" | "Completed" | "Archived";
  groupIds: string[];
  senderIds: string[];
  audience: Contact[];
  steps: Step[];
  excludeRecent: boolean;
  start: string;
  timezone: string;
  windowStart: string;
  windowEnd: string;
  weekdays: boolean;
  interval: number;
  accepted: number;
  replies: number;
  bounced: number;
  confirmed: number;
  created: string;
};
export type Message = {
  status?: string;
  id: string;
  direction: "in" | "out";
  body: string;
  time: string;
};
export type Conversation = {
  id: string;
  campaignId: string;
  contact: Contact;
  senderId: string;
  subject: string;
  messages: Message[];
  unread: boolean;
  archived: boolean;
  category: string;
};
export type Account = {
  password?: string;
  id: string;
  name: string;
  email: string;
  role: "Admin" | "User";
  active: boolean;
  senderIds: string[];
};
export type Suppression = { email: string; reason: string };
export type Template = EmailDesign & {
  id: string;
  name: string;
  subject: string;
  body: string;
};
export type State = {
  currentAccountId?: string;
  hourly?: { hour: number; sent: number; replies: number }[];
  queue?: {
    id: string;
    email: string;
    campaign: string;
    status: string;
    due: string;
    error: string;
  }[];
  version: 1;
  senders: Sender[];
  groups: Group[];
  campaigns: Campaign[];
  conversations: Conversation[];
  accounts: Account[];
  suppression: Suppression[];
  templates: Template[];
  draft: Campaign | null;
  activity: string[];
};
export const uid = () => crypto.randomUUID();
export const emailKey = (email: string) => email.trim().toLowerCase();
export const validEmail = (email: string) =>
  /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email);
export function eligibleAudience(
  groups: Group[],
  ids: string[],
  suppression: Suppression[],
  excludeRecent: boolean,
  now = Date.now(),
) {
  const seen = new Set<string>();
  const blocked = new Set(suppression.map((s) => emailKey(s.email)));
  let duplicates = 0,
    excluded = 0;
  const contacts: Contact[] = [];
  for (const g of groups.filter((g) => ids.includes(g.id)))
    for (const c of g.contacts) {
      const key = emailKey(c.email);
      if (seen.has(key)) {
        duplicates++;
        continue;
      }
      seen.add(key);
      if (
        !validEmail(key) ||
        blocked.has(key) ||
        (excludeRecent &&
          c.lastContact &&
          now - Date.parse(c.lastContact) < 30 * 86400000)
      ) {
        excluded++;
        continue;
      }
      contacts.push({ ...c, email: key });
    }
  return { contacts, duplicates, excluded };
}
export function estimateDays(
  recipients: number,
  steps: Step[],
  senders: Sender[],
  interval = 90,
  windowStart = "09:00",
  windowEnd = "17:00",
) {
  const minutes = (s: string) => {
    const [h, m] = s.split(":").map(Number);
    return h * 60 + m;
  };
  const seconds = Math.max(0, minutes(windowEnd) - minutes(windowStart)) * 60;
  const cap = senders
    .filter((s) => s.status === "Ready")
    .reduce(
      (n, s) =>
        n + Math.min(s.limit, Math.floor(seconds / Math.max(1, interval))),
      0,
    );
  if (!cap) return null;
  return Math.max(
    Math.ceil((recipients * steps.length) / cap),
    Math.ceil(recipients / cap) + steps.reduce((n, s) => n + s.delay, 0),
  );
}
export function replyOnly(
  conversations: Conversation[],
  campaigns: Campaign[],
) {
  return conversations.filter(
    (t) =>
      campaigns.some((c) => c.id === t.campaignId) &&
      t.messages.some((m) => m.direction === "out") &&
      t.messages.some((m) => m.direction === "in"),
  );
}
export function canDeactivate(accounts: Account[], id: string) {
  const a = accounts.find((a) => a.id === id);
  return !(
    a?.active &&
    a.role === "Admin" &&
    accounts.filter((a) => a.active && a.role === "Admin").length === 1
  );
}
export function newCampaign(): Campaign {
  return {
    id: uid(),
    name: "Untitled campaign",
    status: "Draft",
    groupIds: [],
    senderIds: [],
    audience: [],
    steps: [
      {
        subject: "A quick introduction, {{first_name}}",
        body: "Hi {{first_name}},\n\nI wanted to introduce OneSmarter and learn a little more about your team. Would you be open to a short conversation next week?\n\nBest,\nAmmar",
        delay: 0,
      },
    ],
    excludeRecent: true,
    start: "",
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    windowStart: "09:00",
    windowEnd: "17:00",
    weekdays: true,
    interval: 90,
    accepted: 0,
    replies: 0,
    bounced: 0,
    confirmed: 0,
    created: new Date().toISOString(),
  };
}
export const seed = (): State => {
  const names = [
    "Alex Morgan",
    "Jordan Lee",
    "Taylor Reed",
    "Sam Patel",
    "Casey Brooks",
    "Jamie Ellis",
  ];
  const contacts = Array.from({ length: 2526 }, (_, i) => ({
    id: `p${i}`,
    name: names[i % 6],
    company: [
      "Evergreen Health",
      "Northstar Supply",
      "Meridian Labs",
      "Summit Partners",
    ][i % 4],
    email: `${names[i % 6].toLowerCase().replace(" ", ".")}${i}@company.example`,
    ...(i < 8 ? { lastContact: new Date().toISOString() } : {}),
  }));
  const senders: Sender[] = [
    {
      id: "s1",
      name: "Ammar · Primary",
      email: "ammar@onesmarter.example",
      provider: "IONOS",
      host: "smtp.ionos.com",
      port: 465,
      imap: "imap.ionos.com",
      limit: 45,
      status: "Ready",
      sent: 28,
    },
    {
      id: "s2",
      name: "Business development",
      email: "hello@onesmarter.example",
      provider: "PrivateMail",
      host: "",
      port: 465,
      imap: "",
      limit: 50,
      status: "Ready",
      sent: 32,
    },
    {
      id: "s3",
      name: "Partnerships",
      email: "partners@onesmarter.example",
      provider: "IONOS",
      host: "smtp.ionos.com",
      port: 465,
      imap: "imap.ionos.com",
      limit: 40,
      status: "Ready",
      sent: 19,
    },
    {
      id: "s4",
      name: "Outreach",
      email: "connect@onesmarter.example",
      provider: "PrivateMail",
      host: "",
      port: 465,
      imap: "",
      limit: 35,
      status: "Ready",
      sent: 14,
    },
  ];
  const campaign: Campaign = {
    ...newCampaign(),
    id: "c1",
    name: "Clinic introductions",
    status: "Running",
    groupIds: ["g1"],
    senderIds: ["s1", "s2"],
    audience: contacts.slice(0, 840),
    accepted: 500,
    replies: 24,
    bounced: 12,
    confirmed: 40,
    steps: [
      {
        subject: "A better way to connect your team",
        body: "Hi {{first_name}},\n\nWe help teams simplify everyday operations. Would you be open to a quick introduction?\n\nBest,\nAmmar",
        delay: 0,
      },
      {
        subject: "Following up",
        body: "Hi {{first_name}},\n\nJust following up on my introduction. Happy to share more when it suits you.\n\nBest,\nAmmar",
        delay: 3,
      },
    ],
  };
  return {
    version: 1,
    senders,
    groups: [
      {
        id: "g1",
        name: "Clinic introductions",
        description: "Healthcare teams · Midwest",
        contacts: contacts.slice(0, 840),
      },
      {
        id: "g2",
        name: "Supplier contacts",
        description: "Procurement & partnerships",
        contacts: contacts.slice(826, 1406),
      },
      {
        id: "g3",
        name: "Product demo follow-ups",
        description: "Technology & operations",
        contacts: contacts.slice(1406),
      },
    ],
    campaigns: [
      campaign,
      {
        ...newCampaign(),
        id: "c2",
        name: "Supplier partnerships",
        status: "Scheduled",
        groupIds: ["g2"],
        senderIds: ["s3"],
        audience: contacts.slice(826, 1406),
        start: new Date(Date.now() + 86400000).toISOString().slice(0, 16),
      },
      {
        ...newCampaign(),
        id: "c3",
        name: "December product updates",
        status: "Draft",
        groupIds: ["g3"],
      },
    ],
    conversations: [0, 1, 2].map((i) => ({
      id: `t${i}`,
      campaignId: "c1",
      senderId: "s1",
      contact: contacts[i],
      subject: campaign.steps[0].subject,
      unread: i !== 1,
      archived: false,
      category: i === 0 ? "Interested" : "Needs reply",
      messages: [
        {
          id: `m${i}`,
          direction: "out",
          body: campaign.steps[0].body.replace(
            "{{first_name}}",
            names[i].split(" ")[0],
          ),
          time: "Yesterday, 10:24 AM",
        },
        {
          id: `r${i}`,
          direction: "in",
          body: [
            "Hi Ammar,\n\nThanks for reaching out. This sounds interesting. Could you share a little more about how this would work for a team of around 25 people?\n\nBest,\nAlex",
            "Thanks for the introduction! Next Tuesday afternoon works for us. Can you send over a few details before we meet?\n\nJordan",
            "Hello,\n\nCould you send a short overview? I’d like to share it with our operations team.\n\nTaylor",
          ][i],
          time: "Today, 9:42 AM",
        },
      ],
    })),
    accounts: [
      {
        id: "a1",
        name: "Ammar",
        email: "ammar@onesmarter.example",
        role: "Admin",
        active: true,
        senderIds: senders.map((s) => s.id),
      },
      {
        id: "a2",
        name: "Jordan Lee",
        email: "jordan@onesmarter.example",
        role: "User",
        active: true,
        senderIds: ["s1", "s2"],
      },
    ],
    suppression: [
      { email: contacts[9].email, reason: "Unsubscribed" },
      { email: contacts[10].email, reason: "Hard bounce" },
    ],
    templates: [
      {
        id: "tpl1",
        name: "A warm introduction",
        subject: "A quick introduction, {{first_name}}",
        body: campaign.steps[0].body,
      },
      {
        id: "tpl2",
        name: "The friendly follow-up",
        subject: "Following up",
        body: campaign.steps[1].body,
      },
      {
        id: "tpl3",
        name: "Let’s find a time",
        subject: "A time that works for you",
        body: "Hi {{first_name}},\n\nWould Tuesday or Thursday work for a short conversation?\n\nBest,\nAmmar",
      },
    ],
    draft: null,
    activity: ["Workspace created with sample data."],
  };
};
