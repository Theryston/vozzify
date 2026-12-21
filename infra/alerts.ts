export function createAlerts(email: string) {
  new aws.budgets.Budget('MonthlyBudget', {
    name: 'Vozzify - account spend before credits',
    budgetType: 'COST',
    limitAmount: '30',
    limitUnit: 'USD',
    timeUnit: 'MONTHLY',
    costTypes: { includeCredit: false, includeRefund: false },
    notifications: ['ACTUAL', 'FORECASTED'].map((notificationType) => ({
      comparisonOperator: 'GREATER_THAN',
      threshold: 100,
      thresholdType: 'PERCENTAGE',
      notificationType,
      subscriberEmailAddresses: [email],
    })),
  });
  const topic = new aws.sns.Topic('Notifications', {
    name: 'vozzify-backup-alerts',
  });
  new aws.sns.TopicSubscription('BackupEmails', {
    topic: topic.arn,
    protocol: 'email',
    endpoint: email,
  });
  return topic;
}
