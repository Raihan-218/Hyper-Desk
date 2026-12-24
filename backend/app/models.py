import enum
import uuid
from datetime import datetime
from decimal import Decimal

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    Computed,
    DateTime,
    Enum,
    ForeignKey,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# The length of the vectors that the model in retrieval/embedding.py makes.
EMBEDDING_DIMENSIONS = 384


class Base(DeclarativeBase):
    # Fixed names for constraints, so later migrations can refer to them.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


def one_of(values: type[enum.StrEnum], name: str) -> Enum:
    """A text column that only accepts these values."""
    return Enum(values, native_enum=False, create_constraint=True, length=20, name=name)


class Role(enum.StrEnum):
    agent = "agent"
    admin = "admin"


class Category(enum.StrEnum):
    order = "order"
    delivery = "delivery"
    returns = "returns"
    payment = "payment"
    product = "product"
    account = "account"
    complaint = "complaint"
    spam = "spam"
    other = "other"


class Priority(enum.StrEnum):
    low = "low"
    normal = "normal"
    high = "high"


class TicketStatus(enum.StrEnum):
    new = "new"
    processing = "processing"
    needs_review = "needs_review"  # a draft is waiting for a person
    needs_human = "needs_human"  # there is no draft, and handoff_reason says why
    approved = "approved"  # a person approved the reply, and it waits to be sent
    sent = "sent"
    failed = "failed"  # something broke, and the run has the error


class Direction(enum.StrEnum):
    inbound = "inbound"
    outbound = "outbound"


class RunStatus(enum.StrEnum):
    running = "running"
    done = "done"
    failed = "failed"


class DraftStatus(enum.StrEnum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class OutboxStatus(enum.StrEnum):
    pending = "pending"  # goes out at next_attempt_at
    sending = "sending"
    sent = "sent"
    failed = "failed"  # surely not sent
    unsure = "unsure"  # may have been sent, so it is never tried again without a person


class Workspace(Base):
    """One company. Everything a company owns points back to its workspace."""

    __tablename__ = "workspaces"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    # The address customers write to. An incoming email finds its company by this.
    support_email: Mapped[str | None] = mapped_column(String(254), unique=True)
    # Only the companies of demo visitors have this. They are deleted at that time.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    # Always stored in lower case. See normalize_email in security.py.
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(one_of(Role, "role"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    workspace: Mapped[Workspace] = relationship()


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("workspace_id", "content_hash"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    filename: Mapped[str] = mapped_column(String(255))
    # SHA-256 of the file, so the same file can't be added twice.
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    chunks: Mapped[list["Chunk"]] = relationship(
        order_by="Chunk.position", cascade="all, delete-orphan", passive_deletes=True
    )


class Chunk(Base):
    """One passage of a document. This is what search finds and what a reply will quote."""

    __tablename__ = "chunks"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    # Repeated from the document, so every search can filter by company directly.
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]
    heading: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(VECTOR(EMBEDDING_DIMENSIONS), deferred=True)
    # The words of the passage, used to find exact codes. PostgreSQL keeps this up to date.
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english', heading || ' ' || text)", persisted=True),
        deferred=True,
    )


class Ticket(Base):
    """One customer problem, from the first email to the answer."""

    __tablename__ = "tickets"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    customer_email: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(Text)
    # Both are empty until the worker has read the email.
    category: Mapped[Category | None] = mapped_column(one_of(Category, "category"))
    priority: Mapped[Priority | None] = mapped_column(one_of(Priority, "priority"))
    status: Mapped[TicketStatus] = mapped_column(
        one_of(TicketStatus, "status"), default=TicketStatus.new
    )
    handoff_reason: Mapped[str | None] = mapped_column(Text)
    # When the worker was last told about this ticket. Empty means that it still has to be.
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    messages: Mapped[list["Message"]] = relationship(
        order_by="Message.created_at", cascade="all, delete-orphan", passive_deletes=True
    )
    runs: Mapped[list["Run"]] = relationship(
        order_by="Run.created_at", cascade="all, delete-orphan", passive_deletes=True
    )
    delivery: Mapped["OutboxEmail | None"] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", passive_deletes=True
    )


class Message(Base):
    __tablename__ = "messages"
    # Email providers send the same webhook again when they are unsure that it arrived.
    __table_args__ = (UniqueConstraint("workspace_id", "provider_message_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"), index=True
    )
    direction: Mapped[Direction] = mapped_column(one_of(Direction, "direction"))
    body: Mapped[str] = mapped_column(Text)
    provider_message_id: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Run(Base):
    """One attempt by the worker to answer a ticket, and what it used."""

    __tablename__ = "runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[RunStatus] = mapped_column(one_of(RunStatus, "status"))
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(20))
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 6), default=0)
    duration_ms: Mapped[int | None]
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    draft: Mapped["Draft | None"] = relationship(cascade="all, delete-orphan", passive_deletes=True)


class Draft(Base):
    __tablename__ = "drafts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), unique=True
    )
    body: Mapped[str] = mapped_column(Text)
    # What the reviewer changed it to. The original stays, to see how good the drafts are.
    edited_body: Mapped[str | None] = mapped_column(Text)
    status: Mapped[DraftStatus] = mapped_column(
        one_of(DraftStatus, "status"), default=DraftStatus.pending
    )
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    reviewer: Mapped[User | None] = relationship()
    citations: Mapped[list["Citation"]] = relationship(
        order_by="Citation.position", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def final_body(self) -> str:
        return self.body if self.edited_body is None else self.edited_body

    @property
    def reviewer_email(self) -> str | None:
        return self.reviewer.email if self.reviewer else None


class Citation(Base):
    """A sentence from the help docs that backs up a draft."""

    __tablename__ = "citations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    draft_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("drafts.id", ondelete="CASCADE"), index=True
    )
    # Deleting a document empties this, but the quote and its heading stay readable.
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("chunks.id", ondelete="SET NULL"), index=True
    )
    position: Mapped[int]
    heading: Mapped[str] = mapped_column(Text)
    quote: Mapped[str] = mapped_column(Text)


class OutboxEmail(Base):
    """An approved reply on its way to the customer. See mail/outbox.py."""

    __tablename__ = "outbox"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    # Both are unique, so the database itself refuses a second email for the same ticket or draft.
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"), unique=True
    )
    draft_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("drafts.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[OutboxStatus] = mapped_column(
        one_of(OutboxStatus, "status"), default=OutboxStatus.pending
    )
    attempts: Mapped[int] = mapped_column(default=0)
    # While the status is "sending", this is when to stop believing that it still is.
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    error: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    ticket: Mapped[Ticket] = relationship(back_populates="delivery")
    draft: Mapped[Draft] = relationship()
