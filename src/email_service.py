
import os
import smtplib
from email.message import EmailMessage


SMTP_SERVER = "smtp.gmail.com"
SMTP_PORT = 465


def send_email(recipient, subject, body):

    sender = os.environ.get(
        "TENDER_AI_SMTP_EMAIL", ""
    ).strip()

    password = "".join(
        os.environ.get(
            "TENDER_AI_SMTP_APP_PASSWORD", ""
        ).split()
    )

    if not sender or not password:
        return False, "Email credentials are not configured."

    if not recipient or "@" not in recipient:
        return False, "Invalid recipient email address."

    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)

    try:
        with smtplib.SMTP_SSL(
            SMTP_SERVER,
            SMTP_PORT,
            timeout=30
        ) as server:

            server.login(sender, password)
            server.send_message(message)

        return True, "Email sent successfully."

    except Exception as error:
        return False, f"Email delivery failed: {type(error).__name__}"
