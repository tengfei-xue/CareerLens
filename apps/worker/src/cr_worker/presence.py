"""Consumer lifecycle heartbeat for the queue used by CR's dispatcher."""

from celery import bootsteps
from celery.worker.consumer.tasks import Tasks
from cr_core.worker_presence import (
    PRESENCE_INTERVAL_SECONDS,
    TASK_QUEUE,
    presence_client,
    publish_presence,
)


class TaskWorkerPresence(bootsteps.StartStopStep):
    requires = (Tasks,)

    def start(self, consumer):
        self.client = presence_client(consumer.app.conf.broker_url)
        self.key_prefix = consumer.app.conf.broker_transport_options.get("global_keyprefix", "")
        self.consumer = consumer
        self.timer = consumer.timer.call_repeatedly(PRESENCE_INTERVAL_SECONDS, self.publish)
        self.publish()

    def publish(self):
        task_consumer = self.consumer.task_consumer
        if task_consumer and any(queue.name == TASK_QUEUE for queue in task_consumer.queues):
            publish_presence(self.client, key_prefix=self.key_prefix)

    def stop(self, consumer):
        consumer.timer.cancel(self.timer)
        self.client.close()
        # Do not delete a shared marker: another worker may have just refreshed it.
        # Graceful and abrupt exits both expire within the same bounded window.

    shutdown = stop
