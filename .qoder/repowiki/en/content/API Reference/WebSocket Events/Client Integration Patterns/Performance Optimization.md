# Performance Optimization

<cite>
**Referenced Files in This Document**
- [main.py](file://src/qmt_bridge/main.py)
- [sdk.py](file://src/qmt_bridge/sdk.py)
- [qmt_handler.py](file://src/qmt_bridge/app/services/qmt_handler.py)
- [api.py](file://src/qmt_bridge/app/routers/api.py)
- [config.py](file://src/qmt_bridge/app/core/config.py)
- [models.py](file://src/qmt_bridge/app/schemas/models.py)
- [client_usage.py](file://examples/client_usage.py)
</cite>

## Table of Contents
1. [Introduction](#introduction)
2. [Project Structure](#project-structure)
3. [Core Components](#core-components)
4. [Architecture Overview](#architecture-overview)
5. [Detailed Component Analysis](#detailed-component-analysis)
6. [Dependency Analysis](#dependency-analysis)
7. [Performance Considerations](#performance-considerations)
8. [Troubleshooting Guide](#troubleshooting-guide)
9. [Conclusion](#conclusion)
10. [Appendices](#appendices)

## Introduction
This document focuses on performance optimization techniques for WebSocket event consumption and high-frequency market data handling in the QMT Bridge system. It covers batching strategies, async processing patterns using asyncio tasks, resource management best practices, memory-efficient event processing with generators and lazy evaluation, garbage collection tuning for long-running processes, profiling techniques to identify bottlenecks, efficient event queues with bounded capacity, worker pools for parallel processing, scaling strategies for thousands of events per second, CPU usage optimization through efficient algorithms, network I/O optimization with connection reuse, and monitoring approaches for tracking performance metrics and system health.

## Project Structure
The project is organized into a FastAPI-based HTTP/WebSocket service that bridges external clients to the QMT/xtquant trading platform:
- Entry point and lifecycle management
- SDK client for REST and WebSocket interactions
- Service layer wrapping QMT/xtquant calls
- API routes with concurrency control and timeouts
- Configuration center with environment-driven settings
- Data models for requests/responses and events

```mermaid
graph TB
Client["Client App"] --> SDK["QMTClient (SDK)"]
SDK --> HTTP["FastAPI Router"]
HTTP --> Service["QMTService"]
Service --> QMT["xtquant / QMT"]
Service --> Queue["Event Queue"]
Queue --> WS["WebSocket Endpoint"]
WS --> Client
```

**Diagram sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)
- [sdk.py:62-82](file://src/qmt_bridge/sdk.py#L62-L82)

**Section sources**
- [main.py:1-121](file://src/qmt_bridge/main.py#L1-L121)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)
- [sdk.py:1-476](file://src/qmt_bridge/sdk.py#L1-L476)
- [config.py:1-180](file://src/qmt_bridge/app/core/config.py#L1-L180)
- [models.py:1-92](file://src/qmt_bridge/app/schemas/models.py#L1-L92)

## Core Components
- QMTService: Singleton managing QMT connection, callbacks, and event queue; handles reconnect logic and deduplication.
- API Router: Exposes HTTP endpoints with concurrency limiting and timeout protection; includes WebSocket endpoint for event streaming.
- SDK Client: Provides async methods for REST and WebSocket event listening with retry logic and connection reuse.
- Configuration: Centralized settings for timeouts, retries, logging, and safety controls.
- Models: Pydantic models defining request/response contracts and event structures.

Key performance-relevant elements:
- Event queue bridging callback threads to WebSocket consumers
- Concurrency semaphore protecting backend from overload
- Timeouts at multiple layers (connect, operation, API request)
- Retry mechanisms with backoff for resilient networking

**Section sources**
- [qmt_handler.py:35-75](file://src/qmt_bridge/app/services/qmt_handler.py#L35-L75)
- [api.py:31-101](file://src/qmt_bridge/app/routers/api.py#L31-L101)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [config.py:107-154](file://src/qmt_bridge/app/core/config.py#L107-L154)
- [models.py:78-92](file://src/qmt_bridge/app/schemas/models.py#L78-L92)

## Architecture Overview
The architecture separates concerns across layers:
- Client SDK encapsulates HTTP/WebSocket communication and retries
- FastAPI router enforces concurrency limits and timeouts, mapping errors to HTTP status codes
- Service layer interacts with QMT/xtquant, producing events via callbacks
- WebSocket endpoint consumes events from a thread-safe queue and streams them to clients

```mermaid
sequenceDiagram
participant C as "Client"
participant S as "SDK Client"
participant R as "FastAPI Router"
participant V as "QMTService"
participant Q as "Event Queue"
participant W as "WebSocket Endpoint"
C->>S : "REST or WS call"
S->>R : "HTTP request"
R->>R : "Concurrency limit + Timeout"
R->>V : "Call QMT method"
V-->>R : "Result or error"
R-->>S : "HTTP response"
Note over V,Q : "Callbacks enqueue events"
Q-->>W : "Events dequeued"
W-->>C : "WS messages"
```

**Diagram sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [api.py:55-101](file://src/qmt_bridge/app/routers/api.py#L55-L101)
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)

## Detailed Component Analysis

### WebSocket Event Consumption Pipeline
The current pipeline uses a thread-safe queue to bridge QMT callback threads to the asynchronous WebSocket consumer. Events are produced by QMT callbacks and consumed by polling the queue with short sleeps when empty.

Optimization opportunities:
- Replace polling with an asyncio.Queue to eliminate busy-waiting and reduce CPU overhead
- Implement batching to aggregate multiple events before sending to reduce network overhead
- Add bounded capacity to prevent unbounded memory growth under high throughput
- Introduce backpressure to slow producers when consumers lag

```mermaid
flowchart TD
Start(["Callback Produces Event"]) --> Enqueue["Enqueue to Thread-Safe Queue"]
Enqueue --> Consumer{"Consumer Polls Queue"}
Consumer --> |Has Event| Batch["Batch Events (optional)"]
Consumer --> |No Event| Sleep["Short Sleep"]
Batch --> Send["Send JSON to WebSocket"]
Sleep --> Consumer
Send --> Consumer
```

**Diagram sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)

**Section sources**
- [qmt_handler.py:489-534](file://src/qmt_bridge/app/services/qmt_handler.py#L489-L534)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)

### Async Processing Patterns with asyncio Tasks
The SDK demonstrates async patterns for event listening and batch operations:
- listen_events runs as a long-lived task with reconnection logic
- example_7 shows concurrent execution using asyncio.gather for independent queries

Best practices:
- Use asyncio.create_task for fire-and-forget background work
- Employ asyncio.gather for fan-out operations where order does not matter
- Ensure proper cancellation and cleanup in finally blocks

```mermaid
sequenceDiagram
participant App as "Application"
participant Task as "Asyncio Task"
participant SDK as "QMTClient"
participant WS as "WebSocket"
App->>Task : "create_task(listen_events)"
Task->>SDK : "listen_events()"
SDK->>WS : "Connect and loop"
WS-->>SDK : "Messages"
SDK-->>Task : "Handle events asynchronously"
Task-->>App : "Run until cancelled"
```

**Diagram sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [client_usage.py:228-271](file://examples/client_usage.py#L228-L271)

**Section sources**
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)
- [client_usage.py:273-300](file://examples/client_usage.py#L273-L300)

### Resource Management Best Practices
- Connection reuse: SDK creates aiohttp sessions per request; consider session pooling for higher throughput
- Timeout configuration: Multiple layers enforce timeouts to prevent resource leaks
- Graceful shutdown: Lifespan manager ensures QMT service stops cleanly
- Semaphore-based concurrency control prevents overwhelming backend resources

Recommendations:
- Pool aiohttp.ClientSession instances to avoid frequent connect/disconnect overhead
- Tune MAX_CONCURRENT_REQUESTS based on system capacity and QMT terminal limits
- Monitor queue sizes and adjust batch sizes dynamically

**Section sources**
- [main.py:30-67](file://src/qmt_bridge/main.py#L30-L67)
- [api.py:31-53](file://src/qmt_bridge/app/routers/api.py#L31-L53)
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [config.py:136-154](file://src/qmt_bridge/app/core/config.py#L136-L154)

### Memory-Efficient Event Processing Using Generators and Lazy Evaluation
Current implementation builds lists for market data responses. For high-frequency scenarios:
- Use generators to stream bars instead of loading all into memory
- Process events incrementally rather than buffering entire batches
- Apply lazy evaluation for expensive transformations (e.g., DataFrame to dict conversion)

Example pattern:
- Instead of returning full bar lists, yield bars one-by-one to consumers
- Use itertools.islice for bounded iteration over large datasets
- Avoid creating intermediate copies of large objects

[No sources needed since this section provides general guidance]

### Garbage Collection Tuning for Long-Running Processes
For long-running WebSocket consumers:
- Monitor memory growth and set gc thresholds if necessary
- Clear references to processed events promptly
- Use weak references for caches to avoid retaining old data
- Profile with tracemalloc to identify memory leaks

[No sources needed since this section provides general guidance]

### Profiling Techniques to Identify Bottlenecks
- Use cProfile to profile CPU-intensive paths (e.g., market data transformation)
- Enable logging with structured JSON for performance analysis
- Track WebSocket message rates and latencies
- Monitor queue depths and consumer lag

[No sources needed since this section provides general guidance]

### Efficient Event Queues with Bounded Capacity
Current queue is unbounded, risking memory exhaustion under high load:
- Replace with asyncio.Queue(maxsize=N) to apply backpressure
- Configure N based on expected burst rates and memory constraints
- Handle queue full scenarios by dropping oldest events or rejecting producers

**Section sources**
- [qmt_handler.py:61-75](file://src/qmt_bridge/app/services/qmt_handler.py#L61-L75)
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)

### Worker Pools for Parallel Processing
For CPU-intensive event processing:
- Use asyncio.to_thread for blocking operations
- Implement worker pools with asyncio.Semaphore to limit concurrent workers
- Distribute work across multiple coroutines for parallelism

**Section sources**
- [api.py:55-73](file://src/qmt_bridge/app/routers/api.py#L55-L73)

### Scaling Strategies for Thousands of Events Per Second
- Horizontal scaling: Run multiple service instances behind a load balancer
- Vertical scaling: Increase worker processes and tune OS limits
- Sharding: Partition events by symbol or strategy to distribute load
- Caching: Cache frequently accessed data to reduce backend calls

[No sources needed since this section provides general guidance]

### CPU Usage Optimization Through Efficient Algorithms
- Minimize object creation in hot paths
- Use vectorized operations where possible (e.g., pandas/numpy)
- Optimize string formatting and JSON serialization
- Avoid unnecessary conversions between data formats

**Section sources**
- [qmt_handler.py:234-250](file://src/qmt_bridge/app/services/qmt_handler.py#L234-L250)
- [qmt_handler.py:456-486](file://src/qmt_bridge/app/services/qmt_handler.py#L456-L486)

### Network I/O Optimization with Connection Reuse
- Reuse aiohttp sessions across requests to avoid TCP handshake overhead
- Configure connection pooling parameters appropriately
- Implement circuit breakers for failing endpoints
- Use keep-alive connections for WebSocket streams

**Section sources**
- [sdk.py:92-137](file://src/qmt_bridge/sdk.py#L92-L137)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

### Monitoring Approaches for Tracking Performance Metrics
- Health endpoint exposes connection status
- Middleware adds trace IDs and response times
- Structured logging enables centralized log analysis
- Custom metrics can be added for queue depth, event rates, and latency percentiles

**Section sources**
- [main.py:70-103](file://src/qmt_bridge/main.py#L70-L103)
- [config.py:139-154](file://src/qmt_bridge/app/core/config.py#L139-L154)

## Dependency Analysis
The system exhibits clear layering with minimal coupling:
- SDK depends on HTTP/WebSocket APIs but is decoupled from internal implementation
- Router depends on service layer for business logic
- Service layer depends on QMT/xtquant but abstracts vendor-specific details
- Configuration is centralized and injected where needed

Potential circular dependencies are avoided through careful module organization.

```mermaid
graph LR
SDK["SDK"] --> Router["Router"]
Router --> Service["Service"]
Service --> Config["Config"]
Service --> Models["Models"]
Router --> Models
```

**Diagram sources**
- [sdk.py:23-24](file://src/qmt_bridge/sdk.py#L23-L24)
- [api.py:25-27](file://src/qmt_bridge/app/routers/api.py#L25-L27)
- [qmt_handler.py:24-25](file://src/qmt_bridge/app/services/qmt_handler.py#L24-L25)

**Section sources**
- [sdk.py:1-476](file://src/qmt_bridge/sdk.py#L1-L476)
- [api.py:1-377](file://src/qmt_bridge/app/routers/api.py#L1-L377)
- [qmt_handler.py:1-759](file://src/qmt_bridge/app/services/qmt_handler.py#L1-L759)

## Performance Considerations
Key areas for optimization:
- **Event Queue**: Replace polling with asyncio.Queue and implement batching
- **Memory Management**: Use generators for large datasets and clear references promptly
- **Connection Pooling**: Reuse HTTP sessions and configure appropriate pool sizes
- **Concurrency Control**: Tune semaphore limits based on system capacity
- **Profiling**: Regularly profile critical paths to identify bottlenecks
- **Monitoring**: Implement comprehensive metrics for queue depth, latency, and throughput

[No sources needed since this section provides general guidance]

## Troubleshooting Guide
Common issues and solutions:
- **High CPU Usage**: Reduce polling frequency or switch to event-driven queue consumption
- **Memory Leaks**: Monitor with tracemalloc and ensure proper cleanup of processed events
- **Connection Issues**: Implement exponential backoff and circuit breakers
- **Queue Overflow**: Set bounded capacity and implement backpressure mechanisms
- **Slow Responses**: Profile individual components and optimize hot paths

**Section sources**
- [api.py:352-376](file://src/qmt_bridge/app/routers/api.py#L352-L376)
- [sdk.py:423-476](file://src/qmt_bridge/sdk.py#L423-L476)

## Conclusion
The QMT Bridge system provides a solid foundation for WebSocket event consumption and market data handling. By implementing the recommended optimizations—particularly around event queuing, memory efficiency, and connection reuse—the system can scale to handle thousands of events per second while maintaining low latency and resource efficiency. Continuous monitoring and profiling will help identify emerging bottlenecks and guide further optimization efforts.

[No sources needed since this section summarizes without analyzing specific files]

## Appendices

### Example Implementation Patterns

#### Bounded Event Queue with Backpressure
```mermaid
flowchart TD
Producer["Event Producer"] --> Queue["Bounded Queue"]
Queue --> |Full| Backpressure["Apply Backpressure"]
Queue --> |Available| Consumer["Event Consumer"]
Backpressure --> Queue
Consumer --> Process["Process Event"]
```

[No sources needed since this diagram shows conceptual workflow, not actual code structure]

#### Worker Pool Pattern
```mermaid
classDiagram
class WorkerPool {
+int max_workers
+asyncio.Queue task_queue
+list workers
+submit(task)
+shutdown()
}
class Worker {
+asyncio.Task task
+process(event)
}
WorkerPool --> Worker : "manages"
```

[No sources needed since this diagram shows conceptual workflow, not actual code structure]