-- Task 16.3 (file 09 R-28/R-29, RFC C13; DECISIONS.md D-075): the freshness alarm to the team, at most one per real day
-- and status, so a re-run batch or a cron retry does not repeat it. No farmer data here.

CREATE TABLE ops_alarm (
    alarm_day  date NOT NULL,                       -- the real Karachi day the alarm went out (not DEMO_AS_OF)
    status     text NOT NULL CHECK (status IN ('STALE', 'FAILED')),
    detail     text NOT NULL,                       -- the message sent (run ids, dates; never a phone number)
    sent       integer NOT NULL,                    -- team numbers that accepted it (0: none configured / all refused)
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (alarm_day, status)
);
