# Approved outbound templates

Source of truth: `leadflow/actions/templates.py`. Slots are filled only from validated CRM fields
(first name, service label) and configuration (business name, platform, calendar slots).
The LLM never writes outbound text. Every message ends with: `Reply STOP to opt out.`.

## `clarify_v1`

```
Hi {first_name}, thanks for reaching out to {business}! To connect you with the right team, could you tell us {questions} Reply STOP to opt out.
```

## `book_meeting_v1`

```
Hi {first_name}, thanks for sharing the details of your {service} requirement. Our solutions team would like to set up a 30-minute consultation on {platform}. Available slots (IST):
{slots}
Reply with 1, 2 or 3 to confirm, or suggest a time that suits you. Reply STOP to opt out.
```

## `booking_confirmed_v1`

```
Hi {first_name}, your consultation with {business} is confirmed for {slot} IST on {platform}. The meeting invite will follow from our team. Reply STOP to opt out.
```

## `warm_follow_up_v1`

```
Hi {first_name}, thanks for your interest in {service} with {business}. {question}If you'd like, reply with a day that suits you and our team will set up a short call. Reply STOP to opt out.
```

## `nurture_v1`

```
Hi {first_name}, thanks for reaching out to {business}! If you have a project in mind later, just reply here and we'll pick it up. Reply STOP to opt out.
```

## Clarifying-question bank (max 2 per lead, asked once)

* **need**: what you'd like us to help with (for example a website, app, marketing or automation)
* **budget**: roughly what budget you have in mind
* **timeline**: when you'd like to get started

## Warm follow-up question (one, the most useful missing fact)

* **budget**: Could you share a rough budget range so we can suggest the right scope?
* **timeline**: When are you hoping to get started?
* **authority**: Will anyone else be involved in choosing a partner?
