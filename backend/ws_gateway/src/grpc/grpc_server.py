import structlog
from grpc import aio
from libs.event import event_pb2, event_pb2_grpc
from libs.event.codec import EventCodec
from libs.logging import bind_event_context
from src.event.event_dispatcher import event_dispatcher

logger = structlog.get_logger()


@bind_event_context(event_arg_name="request")
class EventService(event_pb2_grpc.EventServiceServicer):
    async def SendEvent(self, request, context):
        # `rpc SendEvent(Event)` — the request *is* the event. Reading
        # `request.event` raised on every call, which is why nothing used it.
        logger.debug("Received event", event_id=request.event_id)
        accepted = await event_dispatcher.send_events_to_clients(
            [EventCodec.to_pydantic(request)]
        )
        return event_pb2.Ack(
            success=accepted, message="Delivered" if accepted else "Enqueue failed"
        )

    async def SendEvents(self, request, context):
        events = request.events
        # Not the events themselves: formatting a protobuf batch to a string
        # cost more than delivering it, and ran even with debug logging off.
        logger.debug("Received events", count=len(events))
        valid = []
        for index, event in enumerate(events):
            try:
                valid.append(EventCodec.to_pydantic(event))
            except (ValueError, TypeError, RecursionError):
                logger.warning("Malformed gateway event", index=index)
        accepted = await event_dispatcher.send_events_to_clients(valid)
        return event_pb2.Ack(
            success=accepted, message="Delivered" if accepted else "Enqueue failed"
        )


async def serve_grpc_server(port: int):
    try:
        server = aio.server()
        event_pb2_grpc.add_EventServiceServicer_to_server(EventService(), server)
        if not server.add_insecure_port(f"[::]:{port}"):
            raise RuntimeError(f"Could not bind gRPC port {port}")
        await server.start()
        logger.info(f"Async gRPC server running on port {port}")
        return server
    except Exception as e:
        logger.critical(f"Error starting gRPC server: {e}")
        raise e
