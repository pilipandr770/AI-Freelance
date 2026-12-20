# Personas

One folder per AI blogger. The code holds what never changes (EU AI Act, safety rules, what the bot can and cannot
do, how orders and payment work); the folder holds who the blogger is.

- `persona.md`: a short header (`name`, names in other alphabets, `gender` m/f for Russian and Ukrainian verb forms,
  `operator_*` = who takes over in each language, `tagline`) and then the role in the blogger's own words:
  who they are, who built and runs them, their story and goal, their audience.
- `themen.md` (optional): the topic list of the editorial desk (`/admin/redaktion`), see the comment at its top.
- Choose the folder with `PERSONA=<folder name>` (default `felix`) or mount another one and set `PERSONA_DIR`.

Services are not described here: each service carries its own description (`app/orders/services/*.py` for business
services, `app/<offer>/offer.py` for own offers such as the horoscope) and is switched off with
`SERVICES_OFF=key1,key2`. A switched-off service disappears from the website, the order form and the bot's knowledge.
