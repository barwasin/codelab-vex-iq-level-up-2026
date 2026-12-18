# CodeLab VEX IQ Level Up

Parent-facing CodeLab competition dashboard with all eight qualification matches for each selected team.

The interface prioritizes team standings, scores and schedules. Update times appear in a compact neutral strip; detailed source and refresh information is available under the expandable competition information section. Score data and automatic refresh behavior are unchanged.

- Teams: 2999A, 2999C, 2999R, 3883A, 3883F, 3883V, 3883X, 3883Y
- Schedule: 18–19 December 2026, iSTEMn Signature Event, Wuxi, China
- World Skills: latest published VEX Events standings, refreshed every two minutes while the page is visible, with a manual refresh button and retrieval timestamps
- Event Teamwork: official qualification standings for ES/MS, separately for Division A/B, with average and highest score. The collector is scheduled every five minutes during this event; runner and cache delays can make updates slower. The open page checks for new data every minute.
- Saved fallback: 18 December 2026, approximately 13:35 China time (UTC+8); successful refreshes are cached per grade on the device
- 63 distinct matches and 67 team profiles
- White, red and black theme; mobile cards, desktop table, team search, China/Thailand time selector

## Publish on GitHub Pages

Place these files at the repository root. In Settings → Pages, choose Deploy from a branch, select main and /(root), then Save.

## Add to a phone home screen

Open the published URL. On iPhone use Safari → Share → Add to Home Screen. On Android use the browser menu → Add to Home screen.

World Skills updates come directly from the public VEX Events season 203 standings, separately for Elementary and Middle School. Retrieval time is shown; it is not the organizer's publication time. If a request fails or returns incomplete data, the last successful data remains visible with an update-failed status. Schedules and award history are saved snapshots and do not refresh automatically.

Event Teamwork standings use the official VEX Events public result widget. The collector starts an empty anonymous web session and uses no account credentials, personal access token, or saved browser cookies. This is not a direct VEX Via connection. The organizer controls publication and the two services can update at different times. Source ranks are retained without recalculating or combining divisions. The displayed source retrieval time is separate from the browser's data check time. A failed refresh preserves the last successful standings and reports the failure.

The data collector workflow is `.github/workflows/event-rankings.yml`, with `update_event_rankings.py` at the repository root. It publishes `event-rankings.json` on the main branch; the client reads the public raw file so data updates do not depend on another Pages build. Scheduled refreshes stop after 20 December 2026 (China time). The workflow can also be run manually. Each active collector stays running for up to 5.5 hours and checks at five-minute start intervals, reducing dependence on delayed GitHub schedule triggers. A queued run can continue after the active job finishes. The interval is a target, not a timing guarantee: job queues, network failures, and source limits can delay new data.

When VEX Events returns HTTP 429, the collector stops the entire batch and honors Retry-After before requesting more data. The last successful ranks and retrieval times remain unchanged; delayed divisions are not marked as freshly fetched. Each batch loads one public event page per grade rather than once per division.

App: https://barwasin.github.io/codelab-vex-iq-level-up-2026/
