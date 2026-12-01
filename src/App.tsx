import Charts from "./Charts";
import TemplateStudio from "./TemplateStudio";
import EmailPreview from "./EmailPreview";
import { templateCss } from "./TemplateStudio";
import {
  useEffect,
  useMemo,
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";
import {
  LayoutDashboard,
  Send,
  Users,
  Mail,
  FileText,
  Inbox,
  Clock,
  ShieldCheck,
  UserRoundCog,
  Settings,
  Plus,
  ArrowUpRight,
  ArrowRight,
  ChevronRight,
  Check,
  Menu,
  X,
  Pause,
  Play,
  Download,
  Archive,
  MessageSquare,
  Search,
  MoreHorizontal,
  LogOut,
  Lock,
  SlidersHorizontal,
} from "lucide-react";
import {
  newCampaign,
  uid,
  replyOnly,
  canDeactivate,
  type State,
  type Page,
  type Campaign,
  type Conversation,
} from "./model";
import {
  Header,
  Badge,
  Toolbar,
  Empty,
  Drawer,
  Tabs,
  download,
  csvCell,
} from "./ui";
import Wizard from "./Wizard";
import Forms, { type Modal } from "./Forms";
const navigation: { name: Page; icon: typeof Mail }[] = [
  { name: "Overview", icon: LayoutDashboard },
  { name: "Campaigns", icon: Send },
  { name: "Recipient Groups", icon: Users },
  { name: "Sender Accounts", icon: Mail },
  { name: "Templates", icon: FileText },
  { name: "Inbox", icon: Inbox },
  { name: "Sending Queue", icon: Clock },
  { name: "Suppression List", icon: ShieldCheck },
];
const tone = (status: string) =>
  [
    "Ready",
    "Running",
    "Active",
    "Completed",
    "Replied",
    "Delivery confirmed",
  ].includes(status)
    ? "green"
    : ["Paused", "Not connected", "Unconfirmed", "Deferred"].includes(status)
      ? "amber"
      : status === "Scheduled"
        ? "blue"
        : "neutral";
export default function App({
  state,
  setState,
  saving,
  refresh,
  operation,
  signOut,
}: {
  state: State;
  setState: Dispatch<SetStateAction<State>>;
  saving: boolean;
  refresh: () => void;
  operation: (path: string, data: unknown) => Promise<void>;
  signOut: () => Promise<void>;
}) {
  const [page, setPage] = useState<Page>("Overview");
  const [wizard, setWizard] = useState(false);
  const [modal, setModal] = useState<Modal | null>(null);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("All");
  const [tab, setTab] = useState("Overview");
  const [toast, setToast] = useState("");
  const [mobile, setMobile] = useState(false);
  const [campaignId, setCampaignId] = useState<string | null>(null);
  const [groupId, setGroupId] = useState<string | null>(null);
  const [conversationId, setConversationId] = useState<string>("t0");
  const [reply, setReply] = useState("");
  const [sendingReply, setSendingReply] = useState(false);
  const [replyRequest, setReplyRequest] = useState<{
    body: string;
    conversation: string;
    id: string;
  } | null>(null);
  const [detail, setDetail] = useState<{ title: string; body: string } | null>(
    null,
  );
  const accountId = state.currentAccountId!;
  const [pagination, setPagination] = useState(0);
  const account =
    state.accounts.find((a) => a.id === accountId) || state.accounts[0];
  const isAdmin = account.role === "Admin";
  const notice = (message: string) => setToast(message);
  useEffect(() => {
    if (toast) {
      const id = setTimeout(() => setToast(""), 5000);
      return () => clearTimeout(id);
    }
  }, [toast]);
  function go(name: Page) {
    setPage(name);
    setWizard(false);
    setCampaignId(null);
    setGroupId(null);
    setSearch("");
    setFilter("All");
    setTab("Overview");
    setPagination(0);
    setMobile(false);
  }
  function commit(patch: Partial<State>, message: string) {
    setState((s) => ({
      ...s,
      ...patch,
      activity: [
        `${new Date().toLocaleString()} · ${message}`,
        ...s.activity,
      ].slice(0, 100),
    }));
    setModal(null);
    notice(message);
  }
  function startCampaign() {
    const draft = state.draft || newCampaign();
    setState((s) => ({ ...s, draft }));
    setPage("Campaigns");
    setWizard(true);
    setCampaignId(null);
  }
  function saveCampaign(c: Campaign) {
    commit(
      {
        campaigns: state.campaigns.some((x) => x.id === c.id)
          ? state.campaigns.map((x) => (x.id === c.id ? c : x))
          : [c, ...state.campaigns],
        draft: null,
      },
      c.status === "Draft"
        ? "Saving draft…"
        : "Submitting campaign for server validation…",
    );
    setWizard(false);
    setCampaignId(c.id);
    setTab("Overview");
  }
  const scopedSenders = isAdmin
    ? state.senders
    : state.senders.filter((s) => account.senderIds.includes(s.id));
  const scopedCampaigns = isAdmin
    ? state.campaigns
    : state.campaigns.filter(
        (c) =>
          c.senderIds.length > 0 &&
          c.senderIds.every((id) => account.senderIds.includes(id)),
      );
  const scopeState = { ...state, senders: scopedSenders };
  const conversations = replyOnly(state.conversations, scopedCampaigns);
  const totals = useMemo(
    () =>
      scopedCampaigns.reduce(
        (a, c) => ({
          sent: a.sent + c.accepted,
          replies: a.replies + c.replies,
          bounced: a.bounced + c.bounced,
          confirmed: a.confirmed + c.confirmed,
        }),
        { sent: 0, replies: 0, bounced: 0, confirmed: 0 },
      ),
    [scopedCampaigns],
  );
  const selectedCampaign = scopedCampaigns.find((c) => c.id === campaignId);
  const selectedGroup = state.groups.find((g) => g.id === groupId);
  const match = (s: string) => s.toLowerCase().includes(search.toLowerCase());

  function updateCampaign(c: Campaign, status: Campaign["status"]) {
    commit(
      {
        campaigns: state.campaigns.map((x) =>
          x.id === c.id ? { ...x, status } : x,
        ),
      },
      `Campaign ${status.toLowerCase()}.`,
    );
  }
  function updateConversation(t: Conversation, p: Partial<Conversation>) {
    setState((s) => ({
      ...s,
      conversations: s.conversations.map((x) =>
        x.id === t.id ? { ...x, ...p } : x,
      ),
    }));
  }
  function exportCampaigns() {
    download(
      "echo-campaigns.csv",
      "Name,Status,Accepted,Confirmed,Bounced,Replies\n" +
        scopedCampaigns
          .map((c) =>
            [
              csvCell(c.name),
              c.status,
              c.accepted,
              c.confirmed,
              c.bounced,
              c.replies,
            ].join(","),
          )
          .join("\n"),
    );
  }
  const currentConversation = conversations.find(
    (t) => t.id === conversationId,
  );
  function campaignTable(list: Campaign[]) {
    return (
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Campaign</th>
              <th>Status</th>
              <th>Audience</th>
              <th>Sent</th>
              <th>Replies</th>
              <th aria-label="Actions" />
            </tr>
          </thead>
          <tbody>
            {list.map((c) => (
              <tr key={c.id}>
                <td>
                  <button
                    className="record-link"
                    onClick={() => {
                      setPage("Campaigns");
                      setCampaignId(c.id);
                      setTab("Overview");
                    }}
                  >
                    <span className="table-icon">
                      <Send size={16} />
                    </span>
                    <span>
                      <strong>{c.name}</strong>
                      <small>
                        {c.steps.length} email{c.steps.length > 1 ? "s" : ""} ·{" "}
                        {c.senderIds.length} senders
                      </small>
                    </span>
                  </button>
                </td>
                <td>
                  <Badge tone={tone(c.status)}>{c.status}</Badge>
                </td>
                <td>{c.audience.length.toLocaleString() || "—"}</td>
                <td>{c.accepted.toLocaleString()}</td>
                <td>{c.replies}</td>
                <td>
                  <button
                    className="icon-button"
                    aria-label={`Open ${c.name}`}
                    onClick={() => {
                      setCampaignId(c.id);
                      setPage("Campaigns");
                      setTab("Overview");
                    }}
                  >
                    <ArrowUpRight size={17} />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!list.length && (
          <Empty
            title="No campaigns found"
            description="Try another filter or create your first campaign."
          />
        )}
      </div>
    );
  }
  return (
    <div className="app">
      <aside className={`sidebar ${mobile ? "open" : ""}`}>
        <a
          className="brand"
          href="#"
          onClick={(e) => {
            e.preventDefault();
            go("Overview");
          }}
        >
          <img src="/logo.png" alt="OneSmarter" />
          <span>
            Echo<small>by OneSmarter</small>
          </span>
        </a>
        <button
          className="workspace-button"
          onClick={() =>
            setDetail({
              title: "Your workspace",
              body: "Echo is connected to your workspace API. Your data is stored on the server. Sending and incoming synchronization are handled by background workers.",
            })
          }
        >
          <span className="workspace-mark">O</span>
          <span>
            OneSmarter workspace<small>Outreach workspace</small>
          </span>
          <ChevronRight size={14} />
        </button>
        <nav>
          {navigation.map(({ name, icon: Icon }) => (
            <button
              key={name}
              className={page === name ? "active" : ""}
              onClick={() => go(name)}
            >
              <Icon size={18} />
              <span>{name}</span>
              {name === "Inbox" && (
                <span className="nav-count">
                  {conversations.filter((t) => t.unread && !t.archived).length}
                </span>
              )}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          {isAdmin && (
            <button
              className={page === "Access" ? "active" : ""}
              onClick={() => go("Access")}
            >
              <UserRoundCog size={18} />
              Access
            </button>
          )}
          <button
            className={page === "Settings" ? "active" : ""}
            onClick={() => go("Settings")}
          >
            <Settings size={18} />
            Settings
          </button>
          <div className="profile">
            <span className="avatar">{account.name.slice(0, 1)}</span>
            <span className="grow">
              <strong>{account.name}</strong>
              <small>{account.role}</small>
            </span>
            <button
              className="icon-button"
              title="Sign out"
              aria-label="Sign out"
              onClick={() => void signOut().catch((e) => notice(String(e)))}
            >
              <LogOut size={16} />
            </button>
          </div>
        </div>
      </aside>
      {mobile && (
        <button
          className="mobile-shade"
          aria-label="Close navigation"
          onClick={() => setMobile(false)}
        />
      )}
      <div className="app-main">
        <header className="topbar">
          <div className="breadcrumb">
            <button
              className="icon-button mobile-menu"
              aria-label="Open navigation"
              onClick={() => setMobile(true)}
            >
              <Menu size={19} />
            </button>
            <span>Workspace</span>
            <ChevronRight size={13} />
            <strong>{page}</strong>
            {wizard && (
              <>
                <ChevronRight size={13} />
                <span>New campaign</span>
              </>
            )}
          </div>
          <div className="topbar-right">
            <span className="demo-indicator">
              <span />
              {saving ? "Saving…" : "Connected"}
            </span>
            <button
              className="icon-button"
              aria-label="About Echo"
              onClick={() =>
                setDetail({
                  title: "Your Echo workspace",
                  body: "Campaigns use queued sending with shared mailbox limits. Credentials are encrypted on the server. Delivery remains unconfirmed unless matched delivery evidence is received. Replies are synchronized from your existing inbox.",
                })
              }
            >
              <ShieldCheck size={18} />
            </button>
          </div>
        </header>
        <main>
          {false && (
            <div role="alert" className="error-banner">
              Changes are being saved.
            </div>
          )}
          {wizard && state.draft ? (
            <Wizard
              state={scopeState}
              draft={state.draft}
              update={(draft) => setState((s) => ({ ...s, draft }))}
              save={saveCampaign}
              close={() => {
                setWizard(false);
                notice("Your unfinished campaign is saved to your account.");
              }}
              addGroup={() => setModal({ kind: "group" })}
              addSender={() =>
                isAdmin
                  ? setModal({ kind: "sender" })
                  : notice("Ask your administrator to assign a sender.")
              }
              notice={notice}
            />
          ) : (
            <>
              {page === "Overview" && (
                <>
                  <Header
                    title="A clear view of your outreach."
                    description="Keep conversations moving, one thoughtful email at a time."
                    action={
                      <button className="primary" onClick={startCampaign}>
                        <Plus size={16} />
                        New campaign
                      </button>
                    }
                  />
                  <div className="overview-status">
                    <span>
                      <span className="live-dot" />
                      All set ·{" "}
                      {
                        scopedSenders.filter((s) => s.status === "Ready").length
                      }{" "}
                      senders ready
                    </span>
                    <span>Workspace activity</span>
                  </div>
                  <div className="metrics">
                    <div>
                      <span>Emails sent</span>
                      <strong>{totals.sent.toLocaleString()}</strong>
                      <small>Accepted by the sending provider</small>
                    </div>
                    <div>
                      <span>Replies</span>
                      <strong>{totals.replies}</strong>
                      <small>Conversations worth continuing</small>
                    </div>
                    <div>
                      <span>Active campaigns</span>
                      <strong>
                        {
                          scopedCampaigns.filter((c) => c.status === "Running")
                            .length
                        }
                      </strong>
                      <small>Sending at your chosen pace</small>
                    </div>
                    <div>
                      <span>Sender capacity</span>
                      <strong>
                        {scopedSenders
                          .filter((s) => s.status === "Ready")
                          .reduce((n, s) => n + s.limit, 0)}
                        <em>/ day</em>
                      </strong>
                      <small>Configured maximum across senders</small>
                    </div>
                  </div>
                  <Charts
                    campaigns={scopedCampaigns}
                    hourly={state.hourly || []}
                  />
                  <div className="overview-grid">
                    <section className="panel activity-panel">
                      <div className="section-heading">
                        <div>
                          <h2>Your campaigns</h2>
                          <p>The next step is always close by.</p>
                        </div>
                        <button
                          className="text-button"
                          onClick={() => go("Campaigns")}
                        >
                          View all
                          <ArrowRight size={15} />
                        </button>
                      </div>
                      {campaignTable(
                        scopedCampaigns.filter((c) => c.status !== "Archived"),
                      )}
                    </section>
                    <section className="panel reply-panel">
                      <div className="section-heading">
                        <h2>Conversations to continue</h2>
                        <MessageSquare size={18} />
                      </div>
                      {conversations
                        .filter((t) => !t.archived)
                        .slice(0, 3)
                        .map((t) => (
                          <button
                            className="reply-preview"
                            key={t.id}
                            onClick={() => {
                              go("Inbox");
                              setConversationId(t.id);
                              updateConversation(t, { unread: false });
                            }}
                          >
                            <span className="avatar">
                              {t.contact.name
                                .split(" ")
                                .map((s) => s[0])
                                .join("")}
                            </span>
                            <span className="grow">
                              <strong>{t.contact.name}</strong>
                              <small>
                                {t.messages.at(-1)?.body.slice(0, 80)}
                              </small>
                            </span>
                            <ChevronRight size={16} />
                          </button>
                        ))}
                      <button
                        className="text-button"
                        onClick={() => go("Inbox")}
                      >
                        Open inbox
                        <ArrowRight size={15} />
                      </button>
                    </section>
                  </div>
                  <div className="overview-grid bottom-grid">
                    <section className="panel">
                      <div className="section-heading">
                        <div>
                          <h2>Sending, with room to breathe</h2>
                          <p>Daily capacity is shared across all campaigns.</p>
                        </div>
                        <button
                          className="text-button"
                          onClick={() => go("Sender Accounts")}
                        >
                          Manage senders
                        </button>
                      </div>
                      {scopedSenders.map((s) => (
                        <div className="capacity-row" key={s.id}>
                          <span className="avatar small">{s.name[0]}</span>
                          <span className="grow">
                            <strong>{s.name}</strong>
                            <small>{s.email}</small>
                          </span>
                          <span className="capacity">
                            <span
                              style={{ width: `${(s.sent / s.limit) * 100}%` }}
                            />
                          </span>
                          <span className="muted">
                            {s.sent} / {s.limit}
                          </span>
                        </div>
                      ))}
                    </section>
                    <section className="panel delivery-note">
                      <ShieldCheck size={23} />
                      <h2>Clear reporting. No guesswork.</h2>
                      <p>
                        Sent means your provider accepted the email. We only
                        mark delivery confirmed when there’s evidence.
                      </p>
                      <div className="delivery-counts">
                        <span>
                          <b>{totals.confirmed}</b>Confirmed
                        </span>
                        <span>
                          <b>
                            {totals.sent - totals.confirmed - totals.bounced}
                          </b>
                          Unconfirmed
                        </span>
                        <span>
                          <b>{totals.bounced}</b>Bounced
                        </span>
                      </div>
                      <button
                        className="text-button"
                        onClick={() => {
                          go("Campaigns");
                          setCampaignId("c1");
                          setTab("Analytics");
                        }}
                      >
                        Explore delivery details
                        <ArrowRight size={15} />
                      </button>
                    </section>
                  </div>
                </>
              )}
              {page === "Campaigns" && !selectedCampaign && (
                <>
                  <Header
                    title="Campaigns"
                    description="A home for your introductions, follow-ups, and next conversations."
                    action={
                      <button className="primary" onClick={startCampaign}>
                        <Plus size={16} />
                        New campaign
                      </button>
                    }
                  />
                  <Tabs
                    tabs={[
                      "All",
                      "Running",
                      "Scheduled",
                      "Draft",
                      "Paused",
                      "Completed",
                      "Archived",
                    ]}
                    active={filter}
                    set={setFilter}
                  />
                  <Toolbar
                    search={search}
                    onSearch={setSearch}
                    refresh={refresh}
                  >
                    <button onClick={exportCampaigns}>
                      <Download size={15} />
                      Export
                    </button>
                  </Toolbar>
                  <section className="panel flush">
                    {campaignTable(
                      scopedCampaigns.filter(
                        (c) =>
                          match(c.name) &&
                          (filter === "All"
                            ? c.status !== "Archived"
                            : c.status === filter),
                      ),
                    )}
                  </section>
                  {state.draft && (
                    <button className="resume-draft" onClick={startCampaign}>
                      <FileText size={18} />
                      <span>
                        Pick up where you left off
                        <strong>{state.draft.name}</strong>
                      </span>
                      <ArrowRight size={18} />
                    </button>
                  )}
                </>
              )}
              {page === "Campaigns" && selectedCampaign && (
                <>
                  <button
                    className="text-button back-link"
                    onClick={() => setCampaignId(null)}
                  >
                    ← All campaigns
                  </button>
                  <Header
                    title={selectedCampaign.name}
                    description={`${selectedCampaign.audience.length.toLocaleString()} recipients · ${selectedCampaign.senderIds.length} sender accounts`}
                    action={
                      <>
                        <Badge tone={tone(selectedCampaign.status)}>
                          {selectedCampaign.status}
                        </Badge>
                        {selectedCampaign.status === "Draft" ? (
                          <button
                            className="primary"
                            onClick={() => {
                              setState((s) => ({
                                ...s,
                                draft: selectedCampaign,
                              }));
                              setWizard(true);
                            }}
                          >
                            Continue editing
                            <ArrowRight size={15} />
                          </button>
                        ) : (
                          selectedCampaign.status !== "Archived" && (
                            <button
                              onClick={() =>
                                updateCampaign(
                                  selectedCampaign,
                                  selectedCampaign.status === "Paused"
                                    ? "Running"
                                    : "Paused",
                                )
                              }
                            >
                              {selectedCampaign.status === "Paused" ? (
                                <Play size={15} />
                              ) : (
                                <Pause size={15} />
                              )}{" "}
                              {selectedCampaign.status === "Paused"
                                ? "Resume"
                                : "Pause"}
                            </button>
                          )
                        )}
                        <button
                          className="icon-button"
                          aria-label="Archive campaign"
                          onClick={() =>
                            updateCampaign(selectedCampaign, "Archived")
                          }
                        >
                          <Archive size={17} />
                        </button>
                      </>
                    }
                  />
                  <Tabs
                    tabs={[
                      "Overview",
                      "Recipients",
                      "Sequence",
                      "Senders",
                      "Schedule",
                      "Activity",
                      "Analytics",
                    ]}
                    active={tab}
                    set={(t) => {
                      setTab(t);
                      setPagination(0);
                      setSearch("");
                    }}
                  />
                  {(tab === "Overview" || tab === "Analytics") && (
                    <>
                      <Charts
                        campaigns={[selectedCampaign]}
                        hourly={selectedCampaign.hourly || []}
                      />
                      <div className="metrics">
                        <div>
                          <span>Sent</span>
                          <strong>{selectedCampaign.accepted}</strong>
                          <small>Accepted by provider</small>
                        </div>
                        <div>
                          <span>Replies</span>
                          <strong>{selectedCampaign.replies}</strong>
                          <small>May overlap delivery outcomes</small>
                        </div>
                        <div>
                          <span>Confirmed</span>
                          <strong>{selectedCampaign.confirmed}</strong>
                          <small>Positive delivery evidence</small>
                        </div>
                        <div>
                          <span>Bounced</span>
                          <strong>{selectedCampaign.bounced}</strong>
                          <small>Reported after acceptance</small>
                        </div>
                      </div>
                      <section className="panel">
                        <h2>
                          {tab === "Analytics"
                            ? "Delivery breakdown"
                            : "Campaign progress"}
                        </h2>
                        <p>
                          {selectedCampaign.accepted} accepted of{" "}
                          {selectedCampaign.audience.length} recipients.
                          Follow-up messages are counted separately in a
                          production delivery report.
                        </p>
                        <div className="progress-track">
                          <span
                            style={{
                              width: `${selectedCampaign.audience.length ? (selectedCampaign.accepted / selectedCampaign.audience.length) * 100 : 0}%`,
                            }}
                          />
                        </div>
                        <div className="review-row">
                          <span className="grow">Delivery unconfirmed</span>
                          <strong>
                            {selectedCampaign.accepted -
                              selectedCampaign.confirmed -
                              selectedCampaign.bounced}
                          </strong>
                        </div>
                        <p>
                          No bounce does not prove delivery. Submission failures
                          are tracked separately in Sending Queue.
                        </p>
                        <button
                          onClick={() =>
                            download(
                              "campaign-report.csv",
                              `Campaign,Accepted,Confirmed,Bounced,Unconfirmed,Replies\n${csvCell(selectedCampaign.name)},${selectedCampaign.accepted},${selectedCampaign.confirmed},${selectedCampaign.bounced},${selectedCampaign.accepted - selectedCampaign.confirmed - selectedCampaign.bounced},${selectedCampaign.replies}`,
                            )
                          }
                        >
                          <Download size={15} />
                          Export report
                        </button>
                      </section>
                    </>
                  )}
                  {tab === "Recipients" && (
                    <>
                      <Toolbar
                        search={search}
                        onSearch={(s) => {
                          setSearch(s);
                          setPagination(0);
                        }}
                        refresh={refresh}
                      />
                      <section className="panel flush">
                        <div className="table-wrap">
                          <table>
                            <thead>
                              <tr>
                                <th>Recipient</th>
                                <th>Company</th>
                                <th>Eligibility</th>
                                <th />
                              </tr>
                            </thead>
                            <tbody>
                              {selectedCampaign.audience
                                .filter((c) => match(c.email + " " + c.name))
                                .slice(pagination * 12, pagination * 12 + 12)
                                .map((c) => (
                                  <tr key={c.id}>
                                    <td>
                                      <strong>{c.name}</strong>
                                      <small>{c.email}</small>
                                    </td>
                                    <td>{c.company || "—"}</td>
                                    <td>
                                      <Badge
                                        tone={
                                          state.suppression.some(
                                            (s) => s.email === c.email,
                                          )
                                            ? "amber"
                                            : "neutral"
                                        }
                                      >
                                        {state.suppression.some(
                                          (s) => s.email === c.email,
                                        )
                                          ? "Suppressed"
                                          : state.conversations.some(
                                                (t) =>
                                                  t.contact.email === c.email &&
                                                  t.campaignId ===
                                                    selectedCampaign.id,
                                              )
                                            ? "Replied"
                                            : "Enrolled"}
                                      </Badge>
                                    </td>
                                    <td>
                                      <button
                                        className="text-button"
                                        onClick={() =>
                                          setDetail({
                                            title: c.name,
                                            body: `${c.email}\nCampaign: ${selectedCampaign.name}\nSender assignment occurs at dispatch.\n\nDelivery evidence is collected from matched mailbox reports. Absence of a bounce does not prove inbox delivery.`,
                                          })
                                        }
                                      >
                                        Details
                                      </button>
                                    </td>
                                  </tr>
                                ))}
                            </tbody>
                          </table>
                        </div>
                        <div className="pagination">
                          <span>Page {pagination + 1}</span>
                          <button
                            disabled={!pagination}
                            onClick={() => setPagination(pagination - 1)}
                          >
                            Previous
                          </button>
                          <button
                            disabled={
                              (pagination + 1) * 12 >=
                              selectedCampaign.audience.filter((c) =>
                                match(c.email + " " + c.name),
                              ).length
                            }
                            onClick={() => setPagination(pagination + 1)}
                          >
                            Next
                          </button>
                        </div>
                      </section>
                    </>
                  )}
                  {tab === "Sequence" && (
                    <div className="sequence-cards">
                      {selectedCampaign.steps.map((s, i) => (
                        <section className="panel" key={i}>
                          <Badge>
                            {i
                              ? `Follow-up ${i} · after ${s.delay} days`
                              : "First email"}
                          </Badge>
                          <h2>{s.subject}</h2>
                          {s.format === "html" ? (
                            <EmailPreview
                              html={s.html || ""}
                              css={templateCss(s)}
                            />
                          ) : (
                            <p className="prewrap">{s.body}</p>
                          )}
                        </section>
                      ))}
                      <p>
                        Sent content stays unchanged. Duplicate this campaign to
                        create a new draft.
                      </p>
                      <button
                        onClick={() => {
                          setState((s) => ({
                            ...s,
                            draft: {
                              ...selectedCampaign,
                              id: uid(),
                              name: selectedCampaign.name + " — copy",
                              status: "Draft",
                              accepted: 0,
                              replies: 0,
                              bounced: 0,
                              confirmed: 0,
                            },
                          }));
                          setWizard(true);
                        }}
                      >
                        Duplicate into a draft
                      </button>
                    </div>
                  )}
                  {tab === "Senders" && (
                    <section className="panel">
                      {state.senders
                        .filter((s) =>
                          selectedCampaign.senderIds.includes(s.id),
                        )
                        .map((s) => (
                          <div className="review-row" key={s.id}>
                            <Mail size={19} />
                            <div className="grow">
                              <strong>{s.name}</strong>
                              <small>{s.email}</small>
                            </div>
                            <Badge tone={tone(s.status)}>{s.status}</Badge>
                            <span>{s.limit} / day</span>
                          </div>
                        ))}
                    </section>
                  )}
                  {tab === "Schedule" && (
                    <section className="panel">
                      <h2>Your sending window</h2>
                      <div className="review-row">
                        <Clock size={19} />
                        <strong>
                          {selectedCampaign.windowStart}–
                          {selectedCampaign.windowEnd}
                        </strong>
                        <span>{selectedCampaign.timezone}</span>
                      </div>
                      <p>
                        {selectedCampaign.weekdays
                          ? "Monday through Friday"
                          : "Every day"}{" "}
                        · at least {selectedCampaign.interval} seconds between
                        messages per sender.
                      </p>
                      <p>
                        Follow-ups stay with their original sender. Paused
                        senders and suppressed contacts are skipped.
                      </p>
                    </section>
                  )}
                  {tab === "Activity" && (
                    <section className="panel">
                      <h2>Workspace activity</h2>
                      {state.activity.slice(0, 12).map((a, i) => (
                        <div className="audit-row" key={i}>
                          <Clock size={15} />
                          <span>{a}</span>
                        </div>
                      ))}
                    </section>
                  )}
                </>
              )}
              {page === "Sender Accounts" && (
                <>
                  <Header
                    title="Your sending accounts"
                    description="One place for your mailboxes. A steady pace for every sender."
                    action={
                      isAdmin && (
                        <button
                          className="primary"
                          onClick={() => setModal({ kind: "sender" })}
                        >
                          <Plus size={16} />
                          Add sender
                        </button>
                      )
                    }
                  />
                  <div className="calm-banner">
                    <ShieldCheck size={20} />
                    <div>
                      <strong>
                        {
                          scopedSenders.filter((s) => s.status === "Ready")
                            .length
                        }{" "}
                        mailboxes ready
                      </strong>
                      <p>
                        Existing mailboxes, unchanged MX records. Connections
                        are tested against your provider.
                      </p>
                    </div>
                  </div>
                  <Toolbar
                    search={search}
                    onSearch={setSearch}
                    refresh={refresh}
                  />
                  <section className="panel flush sender-table">
                    <div className="table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th>Mailbox</th>
                            <th>Outgoing SMTP</th>
                            <th>Incoming IMAP</th>
                            <th>Daily usage</th>
                            <th>Availability</th>
                            <th>Actions</th>
                          </tr>
                        </thead>
                        <tbody>
                          {scopedSenders
                            .filter((s) => match(s.name + s.email + s.provider))
                            .map((s) => (
                              <tr key={s.id}>
                                <td>
                                  <strong>{s.name}</strong>
                                  <small>{s.email}</small>
                                  <Badge>{s.provider}</Badge>
                                </td>
                                <td>
                                  <strong>{s.host || "Not configured"}</strong>
                                  <small>
                                    Port {s.port} ·{" "}
                                    {s.port === 465 ? "TLS" : "STARTTLS"}
                                  </small>
                                </td>
                                <td>
                                  <strong>{s.imap || "Not configured"}</strong>
                                  <small>Port 993 · TLS · Inbox sync</small>
                                </td>
                                <td>
                                  <strong>
                                    {s.sent} / {s.limit}
                                  </strong>
                                  <meter
                                    aria-label={`${s.name} daily usage`}
                                    min="0"
                                    max={s.limit}
                                    value={s.sent}
                                  />
                                  <small>
                                    {Math.max(0, s.limit - s.sent)} remaining
                                  </small>
                                </td>
                                <td>
                                  <Badge tone={tone(s.status)}>
                                    {s.status}
                                  </Badge>
                                </td>
                                <td>
                                  <div className="actions">
                                    <button
                                      aria-label={`Manage ${s.name}`}
                                      onClick={() =>
                                        isAdmin
                                          ? setModal({
                                              kind: "sender",
                                              value: s,
                                            })
                                          : notice(
                                              "Ask your administrator to manage this sender.",
                                            )
                                      }
                                    >
                                      <SlidersHorizontal size={15} />
                                      Manage
                                    </button>
                                    <button
                                      onClick={() =>
                                        commit(
                                          {
                                            senders: state.senders.map((x) =>
                                              x.id === s.id
                                                ? {
                                                    ...x,
                                                    status:
                                                      x.status === "Paused"
                                                        ? "Not connected"
                                                        : "Paused",
                                                  }
                                                : x,
                                            ),
                                          },
                                          s.status === "Paused"
                                            ? "Sender resumed. Test the connection in Manage."
                                            : "Sender paused.",
                                        )
                                      }
                                    >
                                      {s.status === "Paused"
                                        ? "Reconnect"
                                        : "Pause"}
                                    </button>
                                  </div>
                                </td>
                              </tr>
                            ))}
                        </tbody>
                      </table>
                    </div>
                  </section>
                  <section className="panel sender-capacity-chart">
                    <h2>Mailbox capacity</h2>
                    <p>
                      Messages accepted today against each configured daily cap
                    </p>
                    {scopedSenders.map((s) => (
                      <div className="capacity-row" key={s.id}>
                        <strong className="grow">{s.name}</strong>
                        <meter
                          aria-label={s.name + " capacity"}
                          min="0"
                          max={s.limit}
                          value={s.sent}
                        />
                        <span>
                          {s.sent} / {s.limit}
                        </span>
                      </div>
                    ))}
                  </section>
                </>
              )}
              {page === "Recipient Groups" && !selectedGroup && (
                <>
                  <Header
                    title="The people you want to reach"
                    description="Keep contacts organized. Choose a group when you create a campaign."
                    action={
                      <button
                        className="primary"
                        onClick={() => setModal({ kind: "group" })}
                      >
                        <Plus size={16} />
                        Create group
                      </button>
                    }
                  />
                  <Toolbar
                    search={search}
                    onSearch={setSearch}
                    refresh={refresh}
                  />
                  <div className="group-grid">
                    {state.groups
                      .filter((g) => match(g.name + g.description))
                      .map((g, i) => (
                        <button
                          className="panel group-card"
                          key={g.id}
                          onClick={() => {
                            setGroupId(g.id);
                            setSearch("");
                          }}
                        >
                          <span className={`group-icon color-${i % 3}`}>
                            <Users size={24} />
                          </span>
                          <h2>{g.name}</h2>
                          <p>{g.description}</p>
                          <footer>
                            <span>
                              <strong>
                                {g.contacts.length.toLocaleString()}
                              </strong>{" "}
                              contacts
                            </span>
                            <ArrowUpRight size={18} />
                          </footer>
                        </button>
                      ))}
                  </div>
                </>
              )}
              {page === "Recipient Groups" && selectedGroup && (
                <>
                  <button
                    className="text-button back-link"
                    onClick={() => {
                      setGroupId(null);
                      setSearch("");
                    }}
                  >
                    ← All groups
                  </button>
                  <Header
                    title={selectedGroup.name}
                    description={`${selectedGroup.contacts.length.toLocaleString()} contacts · ${selectedGroup.description}`}
                    action={
                      <button
                        onClick={() =>
                          download(
                            "contacts.csv",
                            "email,name,company\n" +
                              selectedGroup.contacts
                                .map((c) =>
                                  [c.email, c.name, c.company]
                                    .map(csvCell)
                                    .join(","),
                                )
                                .join("\n"),
                          )
                        }
                      >
                        <Download size={16} />
                        Export CSV
                      </button>
                    }
                  />
                  <Toolbar
                    search={search}
                    onSearch={(s) => {
                      setSearch(s);
                      setPagination(0);
                    }}
                    refresh={refresh}
                  />
                  <section className="panel flush">
                    <div className="table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th>Contact</th>
                            <th>Company</th>
                            <th>Status</th>
                            <th />
                          </tr>
                        </thead>
                        <tbody>
                          {selectedGroup.contacts
                            .filter((c) => match(c.email + c.name + c.company))
                            .slice(pagination * 12, pagination * 12 + 12)
                            .map((c) => (
                              <tr key={c.id}>
                                <td>
                                  <strong>{c.name}</strong>
                                  <small>{c.email}</small>
                                </td>
                                <td>{c.company || "—"}</td>
                                <td>
                                  <Badge
                                    tone={
                                      state.suppression.some(
                                        (s) => s.email === c.email,
                                      )
                                        ? "amber"
                                        : "neutral"
                                    }
                                  >
                                    {state.suppression.some(
                                      (s) => s.email === c.email,
                                    )
                                      ? "Suppressed"
                                      : "Available"}
                                  </Badge>
                                </td>
                                <td>
                                  <button
                                    className="icon-button"
                                    aria-label={`Inspect ${c.email}`}
                                    onClick={() =>
                                      setDetail({
                                        title: c.name,
                                        body: `${c.email}\n${c.company}\n\nMember of ${state.groups
                                          .filter((g) =>
                                            g.contacts.some(
                                              (p) => p.email === c.email,
                                            ),
                                          )
                                          .map((g) => g.name)
                                          .join(
                                            ", ",
                                          )}.\n\nEmail format is not proof that a mailbox exists.`,
                                      })
                                    }
                                  >
                                    <MoreHorizontal size={18} />
                                  </button>
                                </td>
                              </tr>
                            ))}
                        </tbody>
                      </table>
                    </div>
                    <div className="pagination">
                      <span>Page {pagination + 1}</span>
                      <button
                        disabled={!pagination}
                        onClick={() => setPagination(pagination - 1)}
                      >
                        Previous
                      </button>
                      <button
                        disabled={
                          (pagination + 1) * 12 >=
                          selectedGroup.contacts.filter((c) =>
                            match(c.email + c.name + c.company),
                          ).length
                        }
                        onClick={() => setPagination(pagination + 1)}
                      >
                        Next
                      </button>
                    </div>
                  </section>
                </>
              )}
              {page === "Templates" && (
                <TemplateStudio
                  templates={state.templates}
                  campaigns={scopedCampaigns}
                  save={(t) =>
                    commit(
                      {
                        templates: state.templates.some((x) => x.id === t.id)
                          ? state.templates.map((x) => (x.id === t.id ? t : x))
                          : [...state.templates, t],
                      },
                      "Template saved. Existing campaigns keep their own copy.",
                    )
                  }
                  useTemplate={(t) => {
                    const draft = newCampaign();
                    draft.steps = [{ ...t, templateId: t.id, delay: 0 }];
                    setState((s) => ({ ...s, draft }));
                    setPage("Campaigns");
                    setWizard(true);
                  }}
                />
              )}
              {page === "Inbox" && (
                <>
                  <Header
                    title="Good conversations start here."
                    description="Only replies to emails sent through Echo. Your other mail stays in your mailbox."
                  />
                  <div className="inbox-shell">
                    <aside className="conversation-list">
                      <div className="inbox-filters">
                        <div className="search">
                          <Search size={16} />
                          <input
                            aria-label="Search conversations"
                            placeholder="Find a conversation"
                            value={search}
                            onChange={(e) => setSearch(e.target.value)}
                          />
                        </div>
                        <select
                          aria-label="Conversation filter"
                          value={filter}
                          onChange={(e) => setFilter(e.target.value)}
                        >
                          <option>All</option>
                          <option>Unread</option>
                          <option>Needs reply</option>
                          <option>Archived</option>
                        </select>
                      </div>
                      {conversations
                        .filter(
                          (t) =>
                            match(
                              t.contact.name + t.contact.email + t.subject,
                            ) &&
                            (filter === "Archived"
                              ? t.archived
                              : !t.archived) &&
                            (filter !== "Unread" || t.unread) &&
                            (filter !== "Needs reply" ||
                              t.messages.at(-1)?.direction === "in"),
                        )
                        .map((t) => (
                          <button
                            key={t.id}
                            className={`conversation ${currentConversation?.id === t.id ? "active" : ""}`}
                            onClick={() => {
                              setConversationId(t.id);
                              updateConversation(t, { unread: false });
                              setReply("");
                            }}
                          >
                            <div>
                              <span className="avatar">
                                {t.contact.name
                                  .split(" ")
                                  .map((n) => n[0])
                                  .join("")}
                              </span>
                              <strong>{t.contact.name}</strong>
                              {t.unread && <span className="unread-dot" />}
                            </div>
                            <strong className="conversation-subject">
                              {t.subject}
                            </strong>
                            <p>{t.messages.at(-1)?.body.slice(0, 100)}</p>
                            <small>{t.category}</small>
                          </button>
                        ))}
                    </aside>
                    <section className="thread">
                      {currentConversation ? (
                        <>
                          <header>
                            <div>
                              <h2>{currentConversation.contact.name}</h2>
                              <small>{currentConversation.contact.email}</small>
                            </div>
                            <div className="actions">
                              <button
                                className="icon-button"
                                title="Mark unread"
                                aria-label="Mark unread"
                                onClick={() =>
                                  updateConversation(currentConversation, {
                                    unread: true,
                                  })
                                }
                              >
                                <Mail size={17} />
                              </button>
                              <button
                                className="icon-button"
                                title="Archive conversation"
                                aria-label="Archive conversation"
                                onClick={() => {
                                  updateConversation(currentConversation, {
                                    archived: !currentConversation.archived,
                                  });
                                  setConversationId("");
                                  notice(
                                    currentConversation.archived
                                      ? "Conversation restored."
                                      : "Conversation archived.",
                                  );
                                }}
                              >
                                <Archive size={17} />
                              </button>
                            </div>
                          </header>
                          <div className="thread-context">
                            <Send size={14} />
                            {
                              state.campaigns.find(
                                (c) => c.id === currentConversation.campaignId,
                              )?.name
                            }
                            <span>Follow-ups stopped</span>
                          </div>
                          <div className="messages">
                            {currentConversation.messages.map((m) => (
                              <article
                                className={`message ${m.direction}`}
                                key={m.id}
                              >
                                <div>
                                  <strong>
                                    {m.direction === "out"
                                      ? "You"
                                      : currentConversation.contact.name}
                                  </strong>
                                  <small>{m.time}</small>
                                </div>
                                <p>{m.body}</p>
                                {m.direction === "out" && (
                                  <small className="message-state">
                                    {m.status || "Accepted by provider"}
                                  </small>
                                )}
                              </article>
                            ))}
                          </div>
                          <form
                            className="reply-composer"
                            onSubmit={(e) => {
                              e.preventDefault();
                              if (!reply.trim() || sendingReply) return;
                              const sender = state.senders.find(
                                (s) => s.id === currentConversation.senderId,
                              );
                              if (sender?.status !== "Ready") {
                                notice(
                                  "Reconnect or resume the original sender before replying.",
                                );
                                return;
                              }
                              const request =
                                replyRequest?.body === reply.trim() &&
                                replyRequest.conversation ===
                                  currentConversation.id
                                  ? replyRequest
                                  : {
                                      body: reply.trim(),
                                      conversation: currentConversation.id,
                                      id: uid(),
                                    };
                              setReplyRequest(request);
                              setSendingReply(true);
                              void operation(
                                `conversations/${currentConversation.id}/reply`,
                                { id: request.id, body: request.body },
                              )
                                .then(() => {
                                  setReply("");
                                  setReplyRequest(null);
                                  notice("Reply queued for sending.");
                                })
                                .catch((e) => notice(String(e)))
                                .finally(() => setSendingReply(false));
                            }}
                          >
                            <small>
                              Reply as{" "}
                              {
                                state.senders.find(
                                  (s) => s.id === currentConversation.senderId,
                                )?.email
                              }
                            </small>
                            <textarea
                              aria-label="Reply message"
                              placeholder="Write a thoughtful reply…"
                              value={reply}
                              onChange={(e) => setReply(e.target.value)}
                            />
                            <footer>
                              <small>Queued through your original sender</small>
                              <button
                                className="primary"
                                disabled={!reply.trim() || sendingReply}
                                type="submit"
                              >
                                Send reply
                                <Send size={15} />
                              </button>
                            </footer>
                          </form>
                        </>
                      ) : (
                        <Empty
                          title="Choose a conversation"
                          description="Replies to your campaigns will appear here."
                        />
                      )}
                    </section>
                  </div>
                </>
              )}
              {page === "Sending Queue" && (
                <>
                  <Header
                    title="Sending queue"
                    description="Durable sending jobs, including failures and uncertain submissions."
                  />
                  <Toolbar
                    search={search}
                    onSearch={setSearch}
                    refresh={refresh}
                  />
                  <section className="panel flush">
                    <div className="table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th>Recipient</th>
                            <th>Campaign</th>
                            <th>Status</th>
                            <th>Scheduled</th>
                            <th>Details</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(state.queue || [])
                            .filter((j) =>
                              match(j.email + j.campaign + j.status),
                            )
                            .map((j) => (
                              <tr key={j.id}>
                                <td>{j.email}</td>
                                <td>{j.campaign}</td>
                                <td>
                                  <Badge>{j.status}</Badge>
                                </td>
                                <td>{new Date(j.due).toLocaleString()}</td>
                                <td>
                                  {j.error ||
                                    "Waiting for the next allowed sending slot"}
                                </td>
                              </tr>
                            ))}
                        </tbody>
                      </table>
                      {!state.queue?.length && (
                        <Empty
                          title="Queue is clear"
                          description="Launch a campaign to schedule messages."
                        />
                      )}
                    </div>
                  </section>
                  <p>
                    Uncertain submissions are held for manual provider review to
                    prevent duplicate sends.
                  </p>
                </>
              )}
              {page === "Suppression List" && (
                <>
                  <Header
                    title="Respect every preference"
                    description="These contacts are excluded from every campaign, including new imports."
                    action={
                      <button
                        className="primary"
                        onClick={() => setModal({ kind: "suppress" })}
                      >
                        <Plus size={16} />
                        Block address
                      </button>
                    }
                  />
                  <Toolbar
                    search={search}
                    onSearch={setSearch}
                    refresh={refresh}
                  >
                    <button
                      onClick={() =>
                        download(
                          "suppression.csv",
                          "email,reason\n" +
                            state.suppression
                              .map((s) =>
                                [s.email, s.reason].map(csvCell).join(","),
                              )
                              .join("\n"),
                        )
                      }
                    >
                      <Download size={15} />
                      Export
                    </button>
                  </Toolbar>
                  <section className="panel flush">
                    <div className="table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th>Email address</th>
                            <th>Reason</th>
                            <th>Scope</th>
                          </tr>
                        </thead>
                        <tbody>
                          {state.suppression
                            .filter((s) => match(s.email + s.reason))
                            .map((s) => (
                              <tr key={s.email}>
                                <td>{s.email}</td>
                                <td>
                                  <Badge tone="amber">{s.reason}</Badge>
                                </td>
                                <td>All campaigns</td>
                              </tr>
                            ))}
                        </tbody>
                      </table>
                    </div>
                  </section>
                </>
              )}
              {page === "Access" &&
                (isAdmin ? (
                  <>
                    <Header
                      title="The right access for your team"
                      description="Manage accounts and the sender mailboxes they can use."
                      action={
                        <button
                          className="primary"
                          onClick={() => setModal({ kind: "account" })}
                        >
                          <Plus size={16} />
                          Create account
                        </button>
                      }
                    />
                    <Tabs
                      tabs={["Accounts", "Activity"]}
                      active={tab === "Activity" ? "Activity" : "Accounts"}
                      set={setTab}
                    />
                    {tab === "Activity" ? (
                      <section className="panel">
                        {state.activity.map((a, i) => (
                          <div className="audit-row" key={i}>
                            <Clock size={15} />
                            {a}
                          </div>
                        ))}
                      </section>
                    ) : (
                      <>
                        <Toolbar
                          search={search}
                          onSearch={setSearch}
                          refresh={refresh}
                        />
                        <section className="panel flush">
                          <div className="table-wrap">
                            <table>
                              <thead>
                                <tr>
                                  <th>Account</th>
                                  <th>Role</th>
                                  <th>Status</th>
                                  <th>Senders</th>
                                  <th>Actions</th>
                                </tr>
                              </thead>
                              <tbody>
                                {state.accounts
                                  .filter((a) => match(a.name + a.email))
                                  .map((a) => (
                                    <tr key={a.id}>
                                      <td>
                                        <strong>
                                          {a.name}
                                          {a.id === accountId ? " (you)" : ""}
                                        </strong>
                                        <small>{a.email}</small>
                                      </td>
                                      <td>
                                        <Badge>{a.role}</Badge>
                                      </td>
                                      <td>
                                        <Badge
                                          tone={a.active ? "green" : "neutral"}
                                        >
                                          {a.active ? "Active" : "Deactivated"}
                                        </Badge>
                                      </td>
                                      <td>{a.senderIds.length}</td>
                                      <td>
                                        <div className="actions">
                                          <button
                                            className="text-button"
                                            onClick={() =>
                                              setModal({
                                                kind: "account",
                                                value: a,
                                              })
                                            }
                                          >
                                            Edit
                                          </button>
                                          <button
                                            className="text-button"
                                            disabled={
                                              a.id === accountId ||
                                              !canDeactivate(
                                                state.accounts,
                                                a.id,
                                              )
                                            }
                                            onClick={() => {
                                              if (
                                                a.active &&
                                                !window.confirm(
                                                  `Deactivate ${a.name}? This revokes access to Echo.`,
                                                )
                                              )
                                                return;
                                              commit(
                                                {
                                                  accounts: state.accounts.map(
                                                    (x) =>
                                                      x.id === a.id
                                                        ? {
                                                            ...x,
                                                            active: !x.active,
                                                          }
                                                        : x,
                                                  ),
                                                },
                                                a.active
                                                  ? "Account deactivated."
                                                  : "Account reactivated.",
                                              );
                                            }}
                                          >
                                            {a.active
                                              ? "Deactivate"
                                              : "Reactivate"}
                                          </button>
                                        </div>
                                      </td>
                                    </tr>
                                  ))}
                              </tbody>
                            </table>
                          </div>
                        </section>
                        <p className="footnote">
                          <Lock size={14} />
                          Account and mailbox permissions are enforced by the
                          server.
                        </p>
                      </>
                    )}
                  </>
                ) : (
                  <Empty
                    title="Admin access only"
                    description="Your administrator manages accounts and sender access."
                  />
                ))}
              {page === "Settings" && (
                <>
                  <Header
                    title="Workspace settings"
                    description="Your account and the services behind Echo."
                  />
                  <div className="settings-layout">
                    <section className="panel">
                      <h2>Your account</h2>
                      <p>
                        {account.name} · {account.email}
                      </p>
                      <Badge>{account.role}</Badge>
                      <div className="always">
                        <ShieldCheck size={16} />
                        Your MX records stay unchanged.
                      </div>
                    </section>
                    <section className="panel">
                      <h2>Workspace data</h2>
                      <p>
                        Data is stored on the server. Downloads exclude
                        passwords and encrypted credentials.
                      </p>
                      <button
                        onClick={() =>
                          download(
                            "echo-workspace.json",
                            JSON.stringify(
                              state,
                              (key, value) =>
                                ["password", "credential"].includes(key)
                                  ? undefined
                                  : value,
                              2,
                            ),
                            "application/json",
                          )
                        }
                      >
                        <Download size={16} />
                        Export workspace
                      </button>
                      <p>
                        Database backups and credential-key recovery are managed
                        by your deployment administrator.
                      </p>
                    </section>
                  </div>
                </>
              )}
            </>
          )}
          <footer className="page-footer">
            <span>OneSmarter Echo</span>
            <span>Built for thoughtful outreach.</span>
          </footer>
        </main>
      </div>
      {modal && (
        <Forms
          modal={modal}
          state={state}
          close={() => setModal(null)}
          commit={commit}
          testSender={(id) => operation(`senders/${id}/test`, {})}
        />
      )}{" "}
      {detail && (
        <Drawer title={detail.title} close={() => setDetail(null)}>
          <p className="prewrap">{detail.body}</p>
        </Drawer>
      )}
      {toast && (
        <div className="toast" role="status">
          <Check size={17} />
          <span>{toast}</span>
          <button
            className="icon-button"
            aria-label="Dismiss notification"
            onClick={() => setToast("")}
          >
            <X size={15} />
          </button>
        </div>
      )}
    </div>
  );
}
