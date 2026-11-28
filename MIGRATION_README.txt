HAPPY KEYS FULL MIGRATION

Python start command:
python -m app.main

Alternative:
sh start.sh

Install dependencies:
pip install -r requirements.txt

Environment:
Use .env.example as the variable-name reference.
Actual environment backup is encrypted in secrets/.env.enc.

IMPORTANT:
Configure secrets privately in the hosting provider.
Do not publish .env or share decrypted credentials.
Keep the original VPS running until migration is tested.

Database:
Existing MongoDB connection settings must be configured
on the destination host. External database data is not
automatically copied by this source-code package.
