# UX and Consistency Audit (`v0.31-design-system-v2`)

Status: complete for the visual and code inventory. Method: screenshots supplied by the owner (chat, sidebar, command bar), code reading of `src/start.ts`, `src/rail.ts`, `src/tabs.ts`, `src/chat.ts`, and a read-only inventory of `src/*.ts` and `components.css`. Counts are grep approximations: "uses" counts class attributes in `src/*.ts` and `src/chat_artifacts/*.ts`. Heights marked "computed" come from font size times line height, not browser measurement.

## A. Top findings (ranked)

| # | Finding | Evidence | Severity |
|---|---|---|---|
| 1 | Eight or more action styles for the same job. `.btn` (about 439 uses, 82 primary), `.btn-text` (about 111), `.icon-btn` (about 42), `.chip` (about 61), `.pill` (about 90), `.send`, `.menu-item`, `.tab`, `.seg`. | Inventory, `components.css` | High |
| 2 | Selection has four treatments: tab underline, segment ink fill, accent-soft fill on buttons, and `pill.round` ink fill. A selected chip and a selected tab look like different things. | Inventory | High |
| 3 | The command bar gives model, Web, mic and send the same weight, so none is the obvious next step. | `start.ts:343-406`, owner screenshot | High |
| 4 | Sidebar row hover action and tooltip sit over the source count. The row looks broken. | Owner screenshot 3 | High |
| 5 | Composer does not share the left and right edges of the cards above it. There is no shared measure token. | Owner screenshot 2 | High |
| 6 | Developer terms reach end users. Every assistant message shows "Save as skill", "Save failure as eval" and "Watch" as always-visible buttons. | Owner screenshot 1 | High |
| 7 | Mail is reachable three ways: the pinned mailbox row (`All mail 1595`), the Inbox lane tab (`Inbox 1595`), and the rail Mail item. | Owner screenshot 1, `tabs.ts:568-582`, `rail.ts:86-89` | Medium |
| 8 | Search has three entry points: rail Search, top address-bar trigger, and Cmd+K. Home has three: rail brand, rail Home, command-bar Home chip. Settings has two: rail gear and profile menu item. | Inventory, `rail.ts:129-339`, `tabs.ts:116-262` | Medium |
| 9 | Agent panel toggle appears twice: top bar and the panel header. Both call `toggleAgentRail`. | Inventory, `tabs.ts:312-395`, `main.ts:3669` | Medium |
| 10 | Two disclosures in one answer: "Read 9 sources" and "Referenced emails 20". Same concept, two patterns. | Owner screenshot 1 | Medium |
| 11 | Four suggestion chips sit above the composer, plus chips inside it (tab, web, mic). Up to seven chip-like controls compete for one input. | Owner screenshot 1, `chat.ts:1538` | Medium |
| 12 | Badge variants have no CSS. `.badge.bad` and `.badge.accent` render as the default accent fill, so a "bad" badge is not red. `.btn.sm` has no rule (18 uses), so small buttons are full size. | Inventory, `components.css:116` | Medium |
| 13 | Accordions use six patterns, and two schemes conflict: the rail uses `.acc.closed .acc-body`, settings uses `.acc:not(.open) > .acc-b`. | Inventory, `components.css:222-229, 604` | Medium |
| 14 | Controls below 28 px (declared): `.row-menu` 22, pinned lane tab 24, find-bar icon 24, tile nav 22, compare tile icon 22, address clear 22, notes delete 22, source context 22, composer image remove 18. Computed under 28: `.chip`, `.pill`, `.acc-h`, recording control. | Inventory | Medium |
| 15 | Unstyled components: `.cite-chip` (no CSS), `.clarify-chip` (styled only through `.btn.pill`), `.settings-card` (no base rule). | Inventory | Low |

## B. Navigation and information architecture

Destinations, counting the rail as level 1:

- **Conversation:** rail, Conversations accordion, row. Two clicks, three if the accordion is collapsed. Opens the Chat tab.
- **Mail message:** rail Mail, lane tab (Inbox, Pings, Orders, Promos), mail row, then a mail tab. Three levels plus the tab.
- **News item:** rail News, lane tab (Stories, Tracked, Perspectives), story card, then the reader or original. Three levels plus the reader.
- **Settings:** gear or profile menu, then the settings conversation with "Settings (manual)", then accordions. Two levels plus accordions. The lane filter exists but the rail does not expose it.
- **News settings:** news lane settings tab, a chat pill and two small buttons. Hidden from the rail, reached from three places.
- **Brain:** separate icon in the rail footer.

Grouping problems:

1. The rail mixes four kinds of thing: work surfaces (Mail, News, Drives, Notes), mailboxes (pinned mailbox rows), saved bookmarks, and conversations. Bookmarks such as "Google Calendar Index" sit beside mailboxes with no visual difference.
2. Data sources (mailboxes, news topics) are destinations in one place and filters in another. A user cannot predict where to find "unread".
3. The top bar has three control groups with different rules: back, forward and reload (site tabs only, otherwise disabled placeholders), address field, and actions (autofill, translate, watch, compare, recording, agent toggle). Some are always disabled, which teaches the user to ignore the row.

Proposed grouping (to test in P2):

- **Work** (top): Chat, Mail, News, Drives, Notes. Each shows its own lanes.
- **Your conversations**: Pinned, Recent, Archived. Filter by All, Unread, Pinned.
- **Saved**: bookmarks, moved out of the main list.
- **Account** (footer): Settings, Brain, Profile, theme switch. Telemetry and Feedback move into Settings.
- **Search** is one entry point: the command bar, opened from the address field or Ctrl K. The rail Search button goes.

## C. Colour and text compliance

- `components.css`: 0 hex, 0 rgb, 0 hsl, 0 named colours. Uses `color-mix()` 45 times. Compliant with the hard rule.
- `tokens.css`: 52 hex values, all in the token definitions. Compliant.
- `src/*.ts`: 0 hex literals, 0 `rgb()` calls, 0 inline colour styles. Compliant.
- `src/i18n/catalog.ts`: 0 em dashes, 0 en dashes. Seven spaced hyphens, which the rule allows. Outside the catalog, `rail.ts:345,347` and `mail.ts:3033` use spaced hyphens in visible or title text, which is also allowed. The middle dot is used as a separator, which is allowed.

## D. Core components inventory

| Component | Implementation | Status |
|---|---|---|
| Card | `.card`, `.card-h`, `.card.inset` | Used everywhere, no variants |
| Digest item | `.digest` in `start.ts:162-191` | Own hover and selected rules |
| Conversation row | `renderConversationRow` in `rail.ts:399` (`.row`) | System rows reuse it |
| Composer | `.composer`, `.cbox`, `.cbox-foot` in `chat.ts:1538-1700` | Chips and send mixed in one footer |
| Command bar | `.bigbar` in `start.ts:343-380` | Four controls, equal weight |
| Modal | `.modal-backdrop > .card` | Five variants by class |
| Menu and popover | `.menu` and `.menu-item` | Seven variants by class |
| Banner | `.banner` with `.good`, `.warn`, `.danger` | 35 uses, consistent |
| Toast | `.toast-host` in `main.ts:3874` | Consistent |
| Citation | `.cite` (styled), `.cite-chip` (unstyled) | Two names for one job |
| Product grid | `ca-shop-*` (19 rules) | No `.product-grid` base class |
| Comparison | `ca-cmp-*` (13 rules) | Consistent within artifact |
| Clarify | `.clarify-chips`, `.clarify-chip` | Chip has no own rule |
| Mail row | `.mail-row` | Own states, not shared with `.row` |
| News story | `article.story`, `.tracked-story-card` | Own actions and states |

## E. What the audit means for the plan

- Consolidate into one **button** (4 variants, 3 sizes), one **icon button**, one **chip** (selection as thumb), one **segment**, one **field**, one **row** (conversation, mail, news, system), one **disclosure**, one **menu**. This is P1 and P2.
- Remove the visible dev terms from the default assistant action row. Keep "Copy" and "Regenerate" visible; move "Save as skill", "Save failure as eval" and "Watch" into a single More menu. Renaming is a product decision (see plan section 7).
- Make the command bar the single search entry point, with one primary (send) and one secondary (Web), and move model and mic into the field.
- Merge the duplicate actions in section A8 and A9 into one owner each.
