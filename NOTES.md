# Corgi Work Trial Process Notes

## Nov 18, 10:54 AM: Initial thoughts before starting
**The assessment is graded based on:**
1. Understanding the financial problem: 30 points
2. The working app: 25 points
3. Sandbox integrations: 20 points
4. Live debrief: 15 points
5. Engineering judgement: 10 points

I can choose one track for the work trial out of three options:
1. Policy administration
2. Investmet app
3. Neobank

The main objective across all the tracks is to create both roles in the platform and a consistent and trackable money flow. Connect at least two external services using their sandboxes (Stripe and Plaid are the first to come to mind but we'll see later). In the repository indicate what parts are live and what are simulated. Use US dollars, fictional customer data and tested credentials.

## Nov 18, 11:23 AM: Tracks review
After reading through all the options I've decided to go with track 2: investment app. I've worked with Plaid and Alpaca data before and with late-arriving corrections, which is what the debrief scenario tests.

**Core functionality:**
For customer: fund their account, invest in model portfolios, view portfolio and performance
For operations: check transactions, investigate differences, process corrections. 

**Scenario to get right:** A late dividend arrives after the customer has seen their monthly return. I need to apply it, update the affected figures, and keep the originally reported return visible next to the revised one.

**Assumptions so far (might change):** USD only, no fees, fixed documented prices, penny rounding on fractional shares, deposits are not counted as investment earnings, and a dividend belongs to the period of its ex-date. 

## Nov 18, 11:37 AM: Tech stack and choices
- **Backend**: Python and FastAPI. It's good for working with data, math and has great support among virtually every major fintech API out there. Alpaca and Plaid are well supported for python and I plan to use their sandboxes for the app.
- **Frontend**: React with Vite, TailwindCSS, ShadcnUI. Fast, simple and somewhat default frontend stack for the modern applications. 
- **Architecture**: no microservices for this 48hr project. A monolith with webhook handlers would work great. It's important to separate a monolith once the app is grown and use advanced system design concepts to build reliable backends but that would be an overkill for a 2 days project. When the deadline is tought you need to focus on features and shipping. 
- **Database**: must be an SQL database because ACID is a must-have for this kind of financial application where data consistency essential. I would go with PostgreSQL because I most developers have experience with it and it's the most reliable SQL database out there. I am not going for AWS so instead of RDS I'll use Supabase.
- **Deploy**: Since I am going with a monolith architecture here I won't use AWS services. I can deploy frontend on Vercel and the API on Render maybe (I'll get back to that later). 
- **Auth**: Two seeded users (customer and ops) with demo credentials in the README. Passwords are hashed with argon2, which handles salting itself, and stored in a `users` table in postgres with a role column. FastAPI issues a signed JWT stored in an HttpOnly cookie and checks the role on each route. Every correction records who made it, when and why, so it can be traced to a person.
- No OAuth or sign-up: reviewers just need demo logins for both roles, and those features cost time without showing the money flow.
- **Money handling**: All amounts are stored as exact decimals (NUMERIC in Postgres, Decimal in Python), never floats. A float error in a return calculation is the kind of bug that quietly erodes trust in a financial product.
- **Ledger and corrections**: The ledger is append-only. A correction (like a late dividend) adds new entries and a new version of the affected return and never overwrites history, so the customer's original number stays visible next to the revised one. Incoming events are deduplicated on source + external ID, so the same event sent twice only changes the balance once.

Okay, I think that's about it. I might add some bullet points during the process. Now I will sketch a simple system design for the app. After that with all the information and context available (including this .md file) I will create one global AGENTS.md and two local: one for frontend and one for backend file for more comprehensive AI use and efficient collaboration with Claude Code. 


## Nov 18, 1:12 PM: Finished System Desgin
Finished the high level system design with an architecture below:
![alt](./initial-system-design.svg)
You can view this design in detail in Excalidraw: https://excalidraw.com/#json=44_pNzwQbOMFabduyvMyU,C1oeEomp71A17wXSbaGF7A

Now that I have the problem overview I'll create AGENTS.md files to establish the foundation for AI to understand the infrastructure better. 

## Nov 18, 1:44 PM: AGENTS.md
All the AGENTS.md files based on the whole context of application were created to speed up the development. Now it's time to draft out all the backend api endpoints and generate very simple frontend with AI. I'll get to creating great frontend side and polishing it by the end of this project when all the backend logic works well because no matter how good the UI is if the app doesn't function it's unacceptable user experience.

## Nov 18, 3:30 PM: Frontend
Interactive frontend layout for both roles is done. Very simplistic and minimalistic at this point because the objective was to make it work with mock data and update interactively for both roles. Now the next objective is to write backend with mock data and integrate it to test. Once that is done, I can get to work on sandbox integration, secuirty, database and everything else

## Nov 18, 4:37 PM: Backend Foundation
Backend is introduced now, so the frontend doesn't use mock data anymore. No sandbox integrations or database yet and everything lives in memory on the backend side, but the communication between frontend and backend is established where each part does its job. The backend simulates the whole flow (deposits, orders, the October statement and the late dividend), so every number is calculated from the ledger rather than just copied from the mock data, and it matches my hand calculation (2.06% before the dividend and 2.15% after). Alpaca is simulated for now with a fake custodian that keeps its own records, so reconciliation actually compares two separate sources. A few assumptions I made along the way: a dividend that lands in a month the customer already has a statement for isn't posted automatically, ops has to review it and apply it with a reason, which creates a new statement version and keeps the original. Dividends are only paid on shares held before the ex-date, and if my amount doesn't match the custodian's it gets rejected. Minimum investment is $10 so every order is at least $1 (Alpaca's limit) and deposits are capped at $50,000 for the demo.

## Nov 18, 5:54 PM: Database and Deployment
Moved from in-memory storage to Postgres on Supabase, so now every request runs in one transaction and the database itself enforces the important rules (no duplicate events, only the five ledger accounts, whole-cent dollar amounts and a reason on every correction). Tests run on a local Postgres in Docker so they never touch Supabase. I also changed my mind about deployment and went with Vercel for both the frontend and the API instead of Render, because one domain keeps the login cookie first-party and the backend checks the custodian on each request, so there are no background workers that serverless would break. Because of that I dropped Python to 3.12 and connected through Supabase's transaction pooler. Also found a bug where an evening deposit on the West Coast showed up as tomorrow because dates were taken in UTC, so now timestamps stay in UTC but business dates use US Eastern time since markets and ACH run on New York time. I'm leaving out holiday calendars and cutoff times on purpose, in production these dates would come from the custodian and a market calendar.

Now I've got the working app for both roles. Next step is to integrate sandboxes.

## Nov 18, 6:52 PM: Alpaca Broker API
Integrated the Alpaca Broker API sandbox. I went with the Broker API instead of the paper trading API, because paper trading is just one pre-funded account with no transfers, so I couldn't show a deposit going from pending to available. The demo customer's account is now opened through Alpaca's API with fictional data and a test bank linked, and every new deposit and investment actually goes through Alpaca. A test deposit took about 5 minutes to complete in the sandbox before the money showed up as available, and orders only fill during market hours, so after 4pm ET they just sit as accepted until the next open. The October history and the late dividend stay simulated on purpose, since the sandbox can't backdate activity or produce dividends, and reconciliation now compares my ledger with both sources and labels which one each line came from. Every call to Alpaca is logged with personal data and bank numbers masked, and ops can export that log as evidence for the submission (resetting the demo data keeps it).

Next step is Plaid integration

## Nov 18, 8:10 PM: Plaid
Integrated the Plaid sandbox so now the customer links a bank through Plaid Link every deposit checks the bank's real balance first and the linked account becomes the funding source at Alpaca through a processor token. The interesting part was that Alpaca rejected the bank about 20 seconds after accepting it because it checks that the bank owner's name matches the account holder and Plaid's default test user isn't Alex Rivera. So the demo uses a custom Plaid sandbox user named Alex Rivera with $25,000 in checking which Alpaca approves in about half a minute. If someone links a different bank anyway, the app waits for Alpaca's decision and falls back to Alpaca's test bank on its own instead of leaving deposits stuck. With Alpaca and Plaid both live, the sandbox integrations requirement is covered.

## Nov 18, 8:48 PM: Frontend update and live tests
Updated the frontend to make it obvious what actions are simulated and for which third party APIs are used and how to switch between these two options in the app. Also did some testing on Plaid and Alpaca in real app. Suspect a couple of things to fix with them.

## Nov 18, 9:56 PM: Fixes from live testing
Live testing found that every buy was posted twice, because the page loads two things in parallel and both requests processed the same fill (the in-memory version had a lock that hid this). Fixed with a per-account database lock, fill ids derived from the order and a unique index allowing one fill journal per order, plus a concurrency test. Alpaca's "Populate sandbox" closed the demo account, so setup now reopens it automatically, and the Plaid fallback now waits for Alpaca's approval instead of showing ready too early. The demo now starts at $0 cash so all new money is live, which moved October to 2.57% → 2.68% ($10.17 dividend). Ops got a form to report a late dividend, a statements view, and clickable links to every supporting record. Deposits, investments and corrections now also require an idempotency key stored in the same transaction as the money movement, so a retry replays the first response instead of moving money twice, and the key doubles as Alpaca's order id. The one gap is deposits at Alpaca, since its transfers API takes no client id, so a crash right after Alpaca accepts a deposit leaves an orphan transfer that reconciliation flags.

## Nov 19, 12:27 AM: Finished backend and things to add
Okay I got the main objective. The application is done but there are some points I would like to do before submitting the application:
- Switch to webhooks from polling
- Add different model portfolios a customer can choose
- Test the security even deeper. Add API tests, integration tests, e2e tests
- Redesign and polish frontend/UI

## Nov 19, 2:14 PM: Plaid webhooks and formatting
Switched Plaid to webhooks so the app finds out right away when a customer's bank login breaks or access gets revoked instead of waiting for a deposit to fail. Alpaca stays on polling because its Broker API has no webhooks and its event streams need an always-on worker that Vercel doesn't run. Every webhook is checked against Plaid's signature before anything happens and the bank status always comes from asking Plaid again so duplicate or out of order webhooks can't leave it wrong. The customer gets a Reconnect bank button and deposits pause until they sign in again. I also added one formatting setup for both the backend and the frontend so the code style stays the same everywhere.

## Nov 19, 2:54 PM: Review fixes
Went through some feedback on the app and fixed the parts that mattered most. Reset demo data is now ops only because it wipes the database and empties the live Alpaca account. Ops can now do more than apply a late dividend. They can accept the custodian's amount when it differs from ours or record a deposit we never got or dismiss an event that needs no change or reverse any journal from the ledger. Every one of these needs a reason and keeps the original statement visible next to the new one. I kept the documented price table for valuation even though live Alpaca fills happen at real prices. The debrief numbers need to stay fixed and switching only some prices to real ones would revalue the seeded shares and make the gain look even more wrong. That gap is written down in the README.

## Nov 19, 3:40 PM: Live webhook test and polling fixes
Tested the Plaid webhook on the deployed app. The first try got nothing because that bank was linked before webhooks existed so Plaid had no URL to send to. After linking the bank again Plaid sent the login error webhook and the app verified it and marked the bank as needing a reconnect in under a second. The evidence export also showed the app calling Alpaca way too often. One page load refreshes a few things at once and each one asked Alpaca and every open order was checked on its own every 3 seconds. Now Alpaca gets asked at most once every 5 seconds per account and all open orders come back in one call. Investing and reconciliation still ask fresh every time. I also found that Alpaca keeps old deposits forever so after a reset reconciliation showed them as missing from our ledger and importing one would book money the reset already moved out. Reconciliation now ignores Alpaca activity from before the last reset. Opening statements also doesn't mark them as seen anymore. The page reports it with a separate request so just reading data never changes it.

## Nov 19, 4:52 PM: Final walkthrough
This is where the app ended up.

**For the customer.** The customer links a bank through Plaid Link and every deposit checks the bank's real balance first. The money moves through Alpaca's sandbox as an ACH transfer and stays pending until Alpaca settles it so it can't be invested or counted in account value before it really arrives. The customer picks one of five model portfolios from Conservative to Aggressive and every investment is split into orders by that model and followed until it fills. The portfolio page shows account value and contributions and investment gain as three separate numbers so a deposit never looks like a gain. Statements show the monthly return with a "How was this calculated?" breakdown of the Modified Dietz formula and links to every journal behind it. If Plaid reports that the bank login broke the customer sees a Reconnect bank button and deposits pause until they sign in again.

**For operations.** Ops sees every external event and reviews the ones that touch a month the customer already saw. They can apply it or take the custodian's amount or dismiss it and every choice needs a reason. Reconciliation compares our ledger with the custodian's cash and positions and each transaction and links every difference to the event that resolves it. Any journal can be reversed from the ledger. Corrections show who did what and when and why. The Integrations page lists every Alpaca and Plaid call and every webhook and exports them as evidence.

**The debrief scenario.** The customer saw October at 2.57% on Nov 3. Then the custodian reports a BND dividend with an ex-date of Oct 30. Ops applies it with a reason and that creates a correction and two journals (one on the ex-date and one on the pay date). October gets a new version at 2.68% and the original 2.57% stays right next to it with the reason and links to the records behind both numbers.

**The money underneath.** Everything comes from one double-entry ledger that only ever gets new rows. Every journal sums to zero for dollars and for each fund separately. Every balance is a sum of ledger entries and amounts are exact decimals that never touch floats. Events from Alpaca and Plaid are deduplicated so the same event twice changes nothing and every money-moving request carries an idempotency key so a retry can't move money twice.

**Integrations.** Alpaca's Broker API sandbox opens the customer account and handles the bank link and deposits and orders and fills. Plaid's sandbox handles bank linking and the balance check and the processor token that funds Alpaca and the webhooks for a broken or revoked bank login. The October history and the late dividend and the prices are simulated because the sandboxes can't backdate activity or pay dividends and the debrief numbers have to stay fixed. The app labels every record as live or simulated and the evidence folder has the exported log and screenshots.

**Engineering.** One Vercel project serves the frontend and the FastAPI backend on Supabase Postgres. There are 118 backend tests on a real Postgres and one command checks formatting and lint and types for both apps. Feedback rounds caught real bugs. Reversals were counted wrong in the return and the valuation and a reversal broke the statements page. Shipping code before migrating the database also took production down for a while. All of that is fixed and tested and the health check now reports a database that's behind the code. At the end I also redesigned the UI with a top navigation and Corgi branding.

**What I'd do next.** Close each month automatically so November gets its own statement. Price live fills from real market data instead of the fixed table. Add time-weighted returns once there are daily valuations. Encrypt the Plaid tokens and add a holiday calendar before this goes anywhere near production.
