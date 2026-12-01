-- Task 15.2 (RFC C14 §7, file 06 §3, file 10 scenario 4; DECISIONS.md D-068): threshold alert subscriptions and the alerts
-- they produced. Both hang off wa_user ON DELETE CASCADE, so STOP (handlers._forget) removes them with the farmer.

CREATE TABLE subscription (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_key           text NOT NULL REFERENCES wa_user ON DELETE CASCADE,
    kind               text NOT NULL DEFAULT 'THRESHOLD' CHECK (kind IN ('THRESHOLD')),  -- daily digests: FYP-II S4
    crop_id            text NOT NULL REFERENCES crop,
    mandi_id           text NOT NULL REFERENCES mandi,
    direction          text NOT NULL CHECK (direction IN ('ABOVE', 'BELOW')),
    threshold_per_mann integer NOT NULL CHECK (threshold_per_mann > 0),  -- the farmer's number, Rs per mann (40 kg)
    armed              boolean NOT NULL,          -- false after an alert; re-armed once the price moves back 3% past it
    active             boolean NOT NULL DEFAULT true,
    lang               text NOT NULL CHECK (lang IN ('ru', 'ur', 'en')),  -- language of the request: the alert's language
    to_enc             text NOT NULL,             -- encrypted number (WA_NUMBER_ENC_KEY), kept for sends outside a turn
    opted_in_at        timestamptz NOT NULL,      -- the confirming tap / answer (file 06 §3: explicit opt-in)
    confirm_wamid      text NOT NULL,             -- the WAMID of that confirming message
    last_sent_at       timestamptz,
    created_at         timestamptz NOT NULL DEFAULT now()
);
-- one live subscription per crop × mandi × direction: asking again closes the old row (active = false) and adds a new one
CREATE UNIQUE INDEX subscription_one_active ON subscription (user_key, crop_id, mandi_id, direction) WHERE active;

CREATE TABLE alert_event (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    subscription_id bigint NOT NULL REFERENCES subscription ON DELETE CASCADE,
    user_key        text NOT NULL REFERENCES wa_user ON DELETE CASCADE,
    alert_day       date NOT NULL,                -- the batch day the crossing was evaluated for (caps count per alert_day)
    obs_id          bigint NOT NULL REFERENCES price_obs,  -- the row that crossed: the alert shows its numbers
    channel         text CHECK (channel IN ('text', 'template')),  -- chosen at send time (24 h window, wall clock)
    channel_at      timestamptz,                  -- when the channel was chosen: the template budget counts per Karachi day
    status          text NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued', 'sent', 'not_sent', 'skipped_budget', 'superseded')),  -- superseded: a new number replaced it
    job_id          bigint,
    wamid           text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (subscription_id, alert_day)           -- max 1 alert per subscription per day (ps_v1 alerts)
);
CREATE INDEX alert_event_user_day ON alert_event (user_key, alert_day);
CREATE INDEX alert_event_channel_at ON alert_event (channel, channel_at);
