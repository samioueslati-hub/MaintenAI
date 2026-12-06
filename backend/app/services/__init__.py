"""Business logic. Services own transaction boundaries (via the session factory) and raise
``app.core.errors.AppError`` subclasses; routes only translate HTTP <-> service calls."""
