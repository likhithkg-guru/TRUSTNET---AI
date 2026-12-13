"""Populate the database with clearly synthetic demo incidents.

Usage:  python seed_demo_data.py            (adds demo data if none exists)
        python seed_demo_data.py --reset    (deletes existing demo data first, then re-seeds)

All names, numbers, UPI IDs and URLs are fictional (reserved example.* domains, 'fakebank' UPI handle).
"""
import sys
from datetime import timedelta

from app import create_app
from database.db import db
from database.models import Incident, utcnow, audit
from modules import incident_analyzer as ia

U1, U2, U3, U4 = ("demo.refund.desk@fakebank", "demo.lottery.win@fakebank",
                  "demo.job.fee@fakebank", "demo.invest.club@fakebank")
P1, P2, P3 = "+919000000001", "+919000000002", "+919000000003"
L1, L2, L3 = ("http://secure-kyc-update.example.com/verify", "https://cheap-phones-sale.example.net/item/42",
              "http://job-portal-verify.example.com/pay")

# (days_ago, title, category, description, amount, method, verification, identifiers)
Q1 = "upi://pay?pa=demo.refund.desk@fakebank&pn=Refund%20Desk&am=99"
T1, T2 = "900000000001", "900000000002"
U5, U6, P4, P5 = ("demo.loan.quick@fakebank", "demo.care.line@fakebank", "+919000000004", "+919000000005")
L4 = "http://bank-support-helpdesk.example.org/login"
DEMO = [
    (40, "[DEMO] Fake KYC SMS with refund link", "Phishing",
     "SYNTHETIC RECORD. Message claimed the account would be blocked unless KYC was updated through a link, then asked for a small 'verification' payment.",
     1999, "UPI", "demo_verified", [("upi", U1), ("phone", P1), ("url", L1), ("txn_ref", T1)]),
    (25, "[DEMO] 'Refund desk' caller asked for payment approval", "Impersonation fraud",
     "SYNTHETIC RECORD. Caller said a refund was pending and asked the user to approve a collect request.",
     4500, "UPI", "demo_verified", [("upi", U1), ("phone", P1), ("qr", Q1)]),
    (10, "[DEMO] Marketplace phone never delivered", "Online shopping fraud",
     "SYNTHETIC RECORD. Seller on a fake storefront took advance payment and stopped responding.",
     7800, "UPI", "user_reported", [("upi", U1), ("url", L2), ("txn_ref", T1)]),
    (5, "[DEMO] Lottery message asking for processing fee", "Social engineering",
     "SYNTHETIC RECORD. Message announced a prize and requested a processing fee.",
     500, "UPI", "unverified", [("upi", U2)]),
    (60, "[DEMO] Job offer asking for registration fee", "Job fraud",
     "SYNTHETIC RECORD. 'Recruiter' asked for a refundable registration deposit.",
     2500, "UPI", "user_reported", [("phone", P2), ("upi", U3)]),
    (30, "[DEMO] Second job-offer fee complaint", "Job fraud",
     "SYNTHETIC RECORD. Different job post, same contact number, fee requested through a payment web page.",
     3000, "Net banking", "user_reported", [("phone", P2), ("url", L3)]),
    (15, "[DEMO] Electricity disconnection threat", "Impersonation fraud",
     "SYNTHETIC RECORD. Caller threatened disconnection unless a bill was paid immediately through an app link.",
     1200, "UPI", "demo_verified", [("phone", P3)]),
    (3, "[DEMO] Investment group promising guaranteed returns", "Investment fraud",
     "SYNTHETIC RECORD. Chat group pushed users to a storefront-style page and a personal UPI ID for 'deposits'.",
     10000, "UPI", "unverified", [("upi", U4), ("url", L2)]),
    (20, "[DEMO] Instant loan app processing fee", "Loan fraud",
     "SYNTHETIC RECORD. App promised an instant loan after an upfront 'insurance' payment.",
     3500, "UPI", "user_reported", [("upi", U5), ("phone", P4)]),
    (12, "[DEMO] Loan follow-up from same contact", "Loan fraud",
     "SYNTHETIC RECORD. Same caller number demanded a second payment to 'release' the loan.",
     5200, "UPI", "user_reported", [("phone", P4), ("txn_ref", T2)]),
    (8, "[DEMO] Fake bank customer-care number", "Fake customer-care fraud",
     "SYNTHETIC RECORD. A search-result phone number led to an agent who asked the user to install a remote-access app.",
     15000, "Net banking", "demo_verified", [("phone", P5), ("url", L4)]),
    (6, "[DEMO] Support page asked for card details", "Phishing",
     "SYNTHETIC RECORD. A 'helpdesk' page imitating a bank login collected details; the same page appeared in a prior report.",
     8200, "Debit card", "user_reported", [("url", L4), ("upi", U6), ("txn_ref", T2)]),
    (2, "[DEMO] Digital-arrest style call", "Digital arrest scam",
     "SYNTHETIC RECORD. Caller claimed a parcel contained illegal items and demanded a 'security deposit'.",
     50000, "UPI", "unverified", [("phone", P5), ("upi", U6)]),
]


def seed(reset=False):
    app = create_app()
    with app.app_context():
        existing = Incident.query.filter_by(is_demo=True).count()
        if existing and not reset:
            print(f"{existing} demo incidents already exist. Use --reset to rebuild them.")
            return
        if reset:
            from routes.main_routes import _delete_incidents
            _delete_incidents(Incident.query.filter_by(is_demo=True).all())
            db.session.commit()
        now = utcnow()
        for days, title, cat, desc, amount, method, ver, idents in DEMO:
            when = now - timedelta(days=days, hours=3)
            inc = Incident(title=title, description=desc, category=cat, incident_date=when,
                           transaction_date=when + timedelta(minutes=12), amount=amount, payment_method=method,
                           status="synthetic", is_demo=True, created_at=when + timedelta(hours=1),
                           other_details="Synthetic demo record created by seed_demo_data.py")
            db.session.add(inc)
            db.session.flush()
            inc.case_status = "registered"
            for t, v in idents:
                ia.link_identifier(inc, t, v, "demo_seed", ver)
            ia.update_relationships(inc)
        audit("seed_demo_data")
        db.session.commit()
        print(f"Seeded {len(DEMO)} synthetic incidents.")
        print("Try these in 'Before Fraud':")
        print(f"  UPI with several reports : {U1}")
        print(f"  UPI with one report      : {U2}")
        print(f"  UPI with no record       : demo.clean.merchant@fakebank")
        print(f"  Phone shared by 2 cases  : {P2}")


if __name__ == "__main__":
    seed(reset="--reset" in sys.argv)
