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
        if not task_consumer:
            return
        if task_consumer.consuming_from(TASK_QUEUE):
            publish_presence(self.client, key_prefix=self.key_prefix)
        if any(task_consumer.consuming_from(queue.name) for queue in task_consumer.queues):
            publish_presence(
                self.client, key_prefix=self.key_prefix, worker_name=self.consumer.hostname
            )

    def stop(self, consumer):
        consumer.timer.cancel(self.timer)
        self.client.close()
        # Do not delete a shared marker: another worker may have just refreshed it.
        # Graceful and abrupt exits both expire within the same bounded window.

    shutdown = stop


if __name__ == "__main__":
    import sys

    from cr_core.config import get_settings
    from cr_core.worker_presence import read_worker_presence

    url = get_settings().redis_url.get_secret_value()
    raise SystemExit(0 if read_worker_presence(url, worker_name=sys.argv[1]) == "ready" else 1)
