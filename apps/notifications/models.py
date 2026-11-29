from django.conf import settings
from django.db import models
from django.utils import timezone


class Notification(models.Model):
    TYPE_INFO    = 'info'
    TYPE_SUCCESS = 'success'
    TYPE_PAYMENT = 'payment'
    TYPE_ADMIN   = 'admin'

    PRIORITY_NORMAL    = 'normal'
    PRIORITY_IMPORTANT = 'important'
    PRIORITY_URGENT    = 'urgent'
    PRIORITY_CHOICES = [
        (PRIORITY_NORMAL,    'Normal'),
        (PRIORITY_IMPORTANT, 'Important'),
        (PRIORITY_URGENT,    'Urgent – action required'),
    ]

    # ── Request system ────────────────────────────────────────────────
    REQUEST_AMBASSADOR = 'ambassador'
    REQUEST_CUSTOM     = 'custom'
    REQUEST_CHOICES = [
        ('',                 'Not a request'),
        (REQUEST_AMBASSADOR, 'Ambassador invitation'),
        (REQUEST_CUSTOM,     'Custom request'),
    ]

    ACTION_PENDING  = 'pending'
    ACTION_ACCEPTED = 'accepted'
    ACTION_REJECTED = 'rejected'
    ACTION_CHOICES = [
        (ACTION_PENDING,  'Awaiting response'),
        (ACTION_ACCEPTED, 'Accepted'),
        (ACTION_REJECTED, 'Rejected'),
    ]

    ICONS = {
        'log_added':           '📝',
        'workshop_added':      '🎓',
        'report_generated':    '📊',
        'pptx_generated':      '🖥️',
        'login':               '🔐',
        'logout':              '👋',
        'deletion':            '🗑️',
        'payment_submitted':   '💳',
        'admin_message':       '💬',
        'admin_important':     '⚠️',
        'admin_urgent':        '🚨',
        'ambassador_request':  '🎉',
        'custom_request':      '✉️',
        'ambassador_promoted': '🌟',
        'request_accepted':    '✅',
        'request_rejected':    '❌',
        'default':             '🔔',
    }

    user       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notifications')
    kind       = models.CharField(max_length=32, default='default')
    message    = models.CharField(max_length=1000)
    is_read    = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    sent_by    = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='sent_notifications')

    priority   = models.CharField(max_length=10, choices=PRIORITY_CHOICES, default=PRIORITY_NORMAL, db_index=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)

    # ── Request fields ───────────────────────────────────────────────
    request_type    = models.CharField(max_length=16, choices=REQUEST_CHOICES, blank=True, default='', db_index=True)
    action_status   = models.CharField(max_length=10, choices=ACTION_CHOICES, default=ACTION_PENDING)
    action_taken_at = models.DateTimeField(null=True, blank=True)
    response_note   = models.TextField(blank=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def is_urgent(self):
        return self.priority == self.PRIORITY_URGENT

    @property
    def is_request(self):
        return bool(self.request_type)

    @property
    def is_actionable(self):
        return self.is_request and self.action_status == self.ACTION_PENDING

    @property
    def icon(self):
        return self.ICONS.get(self.kind, self.ICONS['default'])

    @property
    def created_at_display(self):
        delta = timezone.now() - self.created_at
        s = int(delta.total_seconds())
        if s < 60:      return 'just now'
        if s < 3600:    return f'{s // 60}m ago'
        if s < 86400:   return f'{s // 3600}h ago'
        if s < 604800:  return f'{s // 86400}d ago'
        return self.created_at.strftime('%b %d')


def notify(user, message, kind='default', sent_by=None,
           priority=Notification.PRIORITY_NORMAL, request_type=''):
    """Create a notification. Fails silently if user is None."""
    if user is None:
        return None

    valid = {value for value, _ in Notification.PRIORITY_CHOICES}
    if priority not in valid:
        priority = Notification.PRIORITY_NORMAL

    valid_requests = {value for value, _ in Notification.REQUEST_CHOICES}
    if request_type not in valid_requests:
        request_type = ''

    return Notification.objects.create(
        user=user,
        message=message,
        kind=kind,
        sent_by=sent_by,
        priority=priority,
        request_type=request_type,
    )