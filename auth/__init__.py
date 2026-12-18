"""Magic-link sessions for the multi-tenant KPI dashboard.

The HTTP service, mailer, and seed CLI live in this package. Tokens and session
cookies are stored as SHA-256 digests. One email may belong to more than one
organization; a session is valid for exactly one org.
"""
