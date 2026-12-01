# Swift Combine: Publishers, Subscribers and Operators

*A working guide to Apple's Combine framework: the mental model, the operators you'll use every day, the gotchas behind most Combine bugs, and where it stands next to async/await and Observation.*

## Abbreviations

| Abbreviation | Full name |
|---|---|
| API | Application Programming Interface |
| UI | User Interface |
| MVVM | Model–View–ViewModel |
| JSON | JavaScript Object Notation |
| URL | Uniform Resource Locator |
| HTTP | Hypertext Transfer Protocol |
| GCD | Grand Central Dispatch |
| FRP | Functional Reactive Programming |
| WWDC | Apple Worldwide Developers Conference |

---

## 1. Why Combine exists

Before Combine (iOS 13 / macOS 10.15, 2019), an iOS app handled **values that arrive over time** with a different mechanism for each source:

| Source | Classic mechanism |
|---|---|
| Network response | completion-handler closures |
| User typing | target-action, delegates |
| System events | `NotificationCenter` |
| Model changes | KVO (key-value observing), delegates, custom callbacks |
| Timers | `Timer` with a selector or block |

Each has its own threading rules, cancellation story and error handling. Combining them ("search when the user stops typing, but only if the text is 3 or more characters, cancel the previous request, show errors on the main thread") turns into nested callbacks and shared mutable state.

Combine gives all of them **one shape**: a *publisher* that emits values over time and then either finishes or fails. You build pipelines from typed operators, and cancellation, threading and errors are handled the same way everywhere. It's Apple's take on functional reactive programming, in the same family as RxSwift, but integrated with the system frameworks and SwiftUI.

## 2. The mental model

```mermaid
sequenceDiagram
    participant S as Subscriber
    participant P as Publisher
    S->>P: subscribe(subscriber)
    P->>S: receive(subscription)
    S->>P: request(.max(n)) / .unlimited
    P->>S: receive(value) ... up to n
    P->>S: receive(completion:<br/>.finished or .failure)
    Note over S,P: cancel() at any time stops<br/>the flow and frees resources
```

Four roles:

| Role | Protocol / type | Responsibility |
|---|---|---|
| **Publisher** | `Publisher<Output, Failure>` | describes a stream of `Output` values that ends in `.finished` or `.failure(Failure)` |
| **Subscriber** | `Subscriber<Input, Failure>` | receives the subscription, values and the completion |
| **Subscription** | `Subscription` | the live link between them. It carries **demand** (back-pressure) and `cancel()` |
| **Operator** | methods on `Publisher` (`map`, `filter`, …) | a publisher that wraps an upstream publisher and transforms what it emits |

Three rules explain most of Combine's behavior:

1. **Nothing happens until someone subscribes.** Most publishers are *cold*: building a pipeline does no work. `sink` or `assign` starts it.
2. **The types are checked end to end.** `Output` and `Failure` have to line up across every operator. `Failure == Never` means "this stream can't fail", and some APIs (`assign`, the value-only `sink`) require it.
3. **A subscription lives as long as its `AnyCancellable`.** Let the cancellable go out of scope and the pipeline is cancelled at once. This is the most common "my sink never fires" bug.

### The smallest complete example

```swift
import Combine

var cancellables = Set<AnyCancellable>()

[1, 2, 3, 4, 5].publisher                  // Publisher<Int, Never>
    .filter { $0.isMultiple(of: 2) }
    .map { $0 * 10 }
    .sink { print("value:", $0) }          // value: 20, value: 40
    .store(in: &cancellables)              // keep the subscription alive
```

## 3. Where publishers come from

| Kind | Examples | Notes |
|---|---|---|
| Built-in values | `Just(x)`, `Empty()`, `Fail(error:)`, `[a, b].publisher` | `Just` emits one value and finishes |
| System frameworks | `URLSession.shared.dataTaskPublisher(for:)`, `NotificationCenter.default.publisher(for:)`, `Timer.publish(every:on:in:)` | `Timer.publish` needs `.autoconnect()` |
| KVO | `object.publisher(for: \.keyPath)` | for `NSObject` properties |
| Property wrapper | `@Published var query = ""` → `$query` | emits in **willSet**, see §6 |
| Subjects | `PassthroughSubject<T, E>`, `CurrentValueSubject<T, E>` | imperative bridge: call `.send(_:)` |
| Async work | `Future { promise in … }` | runs **immediately** on creation, see §6 |
| Lazy wrapper | `Deferred { … }` | builds the inner publisher per subscriber |

**Subjects** are how you bridge imperative code into Combine:

- `PassthroughSubject`: no stored value. Only subscribers present at the time of `send` get the value. Good for events such as "button tapped" or "logout requested".
- `CurrentValueSubject`: holds a `.value`, and new subscribers get it right away. Good for state.

## 4. The operators you'll actually use

### Transform

| Operator | Use |
|---|---|
| `map`, `compactMap` | transform values, dropping `nil` with `compactMap` |
| `tryMap` | transform with a function that can throw. Changes `Failure` to `Error` |
| `decode(type:decoder:)` | decode JSON `Data` into a `Decodable` |
| `scan` | running accumulation (a running total, state reduction) |
| `removeDuplicates` | skip repeated consecutive values |

### Time

| Operator | Use |
|---|---|
| `debounce(for:scheduler:)` | emit only after a quiet period, for search-as-you-type |
| `throttle(for:scheduler:latest:)` | at most one value per interval, for scroll or location updates |
| `delay`, `timeout` | shift a stream in time, or fail if it goes quiet too long |

### Combine several streams

| Operator | Emits | Typical use |
|---|---|---|
| `combineLatest` | the latest from each, whenever **any** emits (after all have emitted once) | form validation from several fields |
| `merge` | every value from every source, interleaved | several event sources, same type |
| `zip` | pairs, one value from each, in lockstep | wait for two requests to both return |

### Flatten: one value starts another publisher

| Operator | Behavior | Use |
|---|---|---|
| `flatMap` | subscribes to **every** inner publisher, by default with no limit on how many run at once | fan-out; limit it with `flatMap(maxPublishers: .max(n))` |
| `map` + `switchToLatest` | subscribes only to the **latest** inner publisher and cancels the previous one | search: a new query cancels the old request |

### Errors

| Operator | Use |
|---|---|
| `mapError` | convert to your domain error type |
| `catch { _ in Just(fallback) }` | replace a failure with another publisher (the upstream still ends) |
| `replaceError(with:)` | turn a failure into a final value, making `Failure == Never` |
| `retry(n)` | resubscribe on failure. With a cold publisher such as `dataTaskPublisher`, this re-sends the request |

### Threading

| Operator | Affects |
|---|---|
| `receive(on:)` | where **downstream** operators and the subscriber run. Use `DispatchQueue.main` before touching UI |
| `subscribe(on:)` | where the **subscription, request and upstream work** happen |

### Sharing

| Operator | Use |
|---|---|
| `share()` | multicast one upstream to many subscribers, so two subscribers don't trigger two network calls |
| `eraseToAnyPublisher()` | hide the long generic type behind `AnyPublisher<Output, Failure>` at API boundaries |

## 5. Running example: search-as-you-type in MVVM

The classic Combine case pulls most of the above together: debounce the keystrokes, ignore short or repeated queries, cancel requests that are no longer current, handle errors without killing the pipeline, and deliver results on the main thread.

```mermaid
flowchart LR
    Q["$query<br/>(@Published)"] --> D[debounce<br/>300 ms]
    D --> R[removeDuplicates]
    R --> F[filter<br/>count >= 3]
    F --> M["map → API publisher<br/>(errors caught inside)"]
    M --> S[switchToLatest<br/>cancel stale request]
    S --> O[receive on main]
    O --> A["assign to $results"]
```

```swift
import Combine
import Foundation

struct Repo: Decodable, Identifiable {
    let id: Int
    let fullName: String
}

struct SearchResponse: Decodable { let items: [Repo] }

protocol RepoSearching {
    func search(_ query: String) -> AnyPublisher<[Repo], Error>
}

struct GitHubSearch: RepoSearching {
    func search(_ query: String) -> AnyPublisher<[Repo], Error> {
        var components = URLComponents(string: "https://api.github.com/search/repositories")!
        components.queryItems = [URLQueryItem(name: "q", value: query)]
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase

        return URLSession.shared.dataTaskPublisher(for: components.url!)
            .tryMap { output in
                guard let http = output.response as? HTTPURLResponse,
                      200..<300 ~= http.statusCode else {
                    throw URLError(.badServerResponse)
                }
                return output.data
            }
            .decode(type: SearchResponse.self, decoder: decoder)
            .map(\.items)
            .eraseToAnyPublisher()
    }
}

final class SearchViewModel: ObservableObject {
    @Published var query = ""
    @Published private(set) var results: [Repo] = []
    @Published private(set) var errorMessage: String?

    init(api: RepoSearching = GitHubSearch()) {
        $query
            .debounce(for: .milliseconds(300), scheduler: DispatchQueue.main)
            .removeDuplicates()
            .filter { $0.count >= 3 }
            .map { [weak self] query -> AnyPublisher<[Repo], Never> in
                api.search(query)
                    .catch { error -> Just<[Repo]> in      // handle errors INSIDE,
                        self?.reportError(error)           // so the outer pipeline survives
                        return Just([])
                    }
                    .eraseToAnyPublisher()
            }
            .switchToLatest()                               // cancel stale requests
            .receive(on: DispatchQueue.main)
            .assign(to: &$results)                          // no AnyCancellable needed
    }

    private func reportError(_ error: Error) {
        DispatchQueue.main.async { self.errorMessage = error.localizedDescription }
    }
}
```

Points worth noticing:

- **The `catch` is inside the inner publisher.** If it were on the outer chain, the first network error would end the `$query` subscription for good, and search would silently stop working.
- **`switchToLatest`, not `flatMap`.** With `flatMap`, a slow response for "swi" could arrive after the one for "swift" and overwrite the newer results.
- **`assign(to: &$results)`** (iOS 14+) ties the subscription to the lifetime of the `@Published` property. There's no `AnyCancellable` to store and no retain cycle. The older `assign(to:on: self)` *does* hold a strong reference to `self` and leaks.
- **The `RepoSearching` protocol** makes the view model testable with a stub that returns `Just(...)` or `Fail(...)`.

The SwiftUI view just binds to it:

```swift
import SwiftUI

struct SearchView: View {
    @StateObject private var vm = SearchViewModel()
    var body: some View {
        NavigationStack {
            List(vm.results) { Text($0.fullName) }
                .searchable(text: $vm.query)
        }
    }
}
```

## 6. Gotchas that cause most Combine bugs

| Symptom | Cause | Fix |
|---|---|---|
| `sink` never fires | the `AnyCancellable` was discarded and the subscription cancelled at once | `.store(in: &cancellables)`, or keep a property |
| View controller never deallocates | `sink { self.… }` captures `self` strongly, and `self` owns the cancellable | `[weak self]`, or `assign(to: &$prop)` |
| Pipeline stops forever after one error | a failure **terminates** the stream, so operators after it never receive values again | handle errors inside the `flatMap` / `map`+`switchToLatest` inner publisher |
| UI updated from a background thread (purple runtime warning) | `dataTaskPublisher` delivers on a URLSession queue | `.receive(on: DispatchQueue.main)` right before the UI work |
| Updates pause while the user scrolls | `receive(on: RunLoop.main)` delivers in the default run-loop mode only | use `DispatchQueue.main` for UI delivery |
| Sink reads the **old** value of the property | `@Published` emits in `willSet`. The property still holds the old value | use the value passed to the closure, not `self.property` |
| Request fires even though nobody subscribed, or only once for many subscribers | `Future` runs its closure **eagerly** on creation and caches the result | wrap it: `Deferred { Future { … } }` |
| Two network calls for one pipeline | two subscribers to a cold publisher each start their own work | `.share()` (or `multicast` with a subject) |
| Old results overwrite new ones | `flatMap` keeps every inner request alive | `map` + `switchToLatest` |
| Unbounded parallel work | `flatMap` defaults to unlimited concurrent publishers | `flatMap(maxPublishers: .max(3))` |
| `send` on a subject does nothing | the subject already completed, or nobody was subscribed (a `PassthroughSubject` doesn't buffer) | check the completion, or use `CurrentValueSubject` |
| Error mentions an enormous generic type | the operator chain's real type leaked through an API | `.eraseToAnyPublisher()` at boundaries |

## 7. Testing Combine code

Make the scheduler and the dependencies injectable, then assert on collected output:

```swift
import XCTest
import Combine

final class SearchViewModelTests: XCTestCase {
    struct StubSearch: RepoSearching {
        let result: Result<[Repo], Error>
        func search(_ query: String) -> AnyPublisher<[Repo], Error> {
            result.publisher.eraseToAnyPublisher()
        }
    }

    func testResultsArriveAfterDebounce() {
        let repo = Repo(id: 1, fullName: "apple/swift")
        let vm = SearchViewModel(api: StubSearch(result: .success([repo])))
        let exp = expectation(description: "results")

        let c = vm.$results
            .dropFirst()                       // skip the initial []
            .sink { if $0.count == 1 { exp.fulfill() } }

        vm.query = "swift"
        wait(for: [exp], timeout: 1.0)
        c.cancel()
    }
}
```

For time-based operators, injecting a test scheduler (for example the open-source `CombineSchedulers` package's `TestScheduler`) lets you advance a virtual clock instead of waiting on real time.

## 8. Combine today: async/await and Observation

Since 2021, Apple's new APIs have centered on **Swift Concurrency** (`async`/`await`, `AsyncSequence`), and since iOS 17 on the **Observation** framework (`@Observable`) for SwiftUI state. Combine isn't deprecated and is still widely used, but it gets few new features. A reasonable split in 2026:

| Need | Prefer |
|---|---|
| A one-off async call (a fetch, a save) | `async`/`await` |
| SwiftUI view-model state on iOS 17+ | `@Observable` (Observation) |
| SwiftUI state on iOS 13–16 | `ObservableObject` + `@Published` (Combine) |
| Time-based stream processing: debounce, throttle, combineLatest, switchToLatest | Combine, or `AsyncSequence` with the swift-async-algorithms package |
| Existing Combine-heavy code | keep it, and bridge at the edges |

Bridging is simple in both directions:

```swift
// Combine -> async/await (iOS 15+)
for await value in $query.values {
    print(value)
}

// async/await -> Combine
func load() -> AnyPublisher<[Repo], Error> {
    Deferred {
        Future { promise in
            Task {
                do { promise(.success(try await api.fetchRepos())) }
                catch { promise(.failure(error)) }
            }
        }
    }
    .eraseToAnyPublisher()
}
```

## 9. Cheat sheet

```mermaid
flowchart TD
    A[Values over time?] -->|no, single result| B[async/await]
    A -->|yes| C{Need time operators<br/>or stream combining?}
    C -->|no, just UI state| D["@Observable (iOS 17+)<br/>or @Published"]
    C -->|yes| E[Combine pipeline]
    E --> F{One value triggers<br/>async work?}
    F -->|latest only| G[map + switchToLatest]
    F -->|all, bounded| H["flatMap(maxPublishers:)"]
    E --> I[Errors: catch inside<br/>the inner publisher]
    E --> J[UI: receive on<br/>DispatchQueue.main]
    E --> K["Lifetime: store(in:)<br/>or assign(to: &$x)"]
```

## 10. Conclusions

1. **Combine gives every asynchronous source one shape**, a typed `Publisher<Output, Failure>`, so threading, cancellation and errors are handled the same way everywhere.
2. **Subscriptions are lazy and owned.** Nothing runs until you subscribe, and everything stops when the `AnyCancellable` goes away. Store it, and capture `self` weakly.
3. **Errors end the stream.** Handle them inside the inner publisher so long-lived pipelines (UI bindings) survive a failed request.
4. **Pick the flattening operator deliberately.** `switchToLatest` for "only the newest matters", `flatMap(maxPublishers:)` for bounded fan-out.
5. **Know where it fits in 2026.** Use `async`/`await` for one-off work, Observation for SwiftUI state on iOS 17+, and Combine for time-based stream composition and existing codebases, bridging with `.values` and `Deferred { Future }`.

*References: Apple's [Combine documentation](https://developer.apple.com/documentation/combine) and WWDC 2019 sessions "Introducing Combine" and "Combine in Practice". API availability: Combine iOS 13+, `assign(to: &$x)` iOS 14+, `publisher.values` iOS 15+, Observation iOS 17+.*
