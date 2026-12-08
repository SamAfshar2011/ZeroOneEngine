// ZeroOne Engine: exact ordered exhaustive multiplier search.
// C++17, standard library only. No BFS and no heuristic skipping.
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
#include <charconv>

#if defined(_MSC_VER) && defined(_M_X64)
#include <intrin.h>
#endif

namespace {
constexpr uint32_t TAIL_BASE = 1000000U;
constexpr uint64_t TAIL9_BASE = 1000000000ULL;
using Clock = std::chrono::steady_clock;

uint64_t parse_u64(const char* s, const char* label) {
    const std::string value(s);
    if (value.empty() || value[0] == '-' || value[0] == '+') {
        throw std::invalid_argument(std::string("Invalid ") + label);
    }
    uint64_t n = 0;
    auto result = std::from_chars(value.data(), value.data() + value.size(), n);
    if (result.ec != std::errc() || result.ptr != value.data() + value.size()) {
        throw std::invalid_argument(std::string("Invalid uint64 value for ") + label);
    }
    return n;
}

// Multiply two uint64 values as decimal digits. Portable exact fallback for MSVC.
std::string decimal_product(uint64_t a, uint64_t b) {
    const std::string x = std::to_string(a);
    const std::string y = std::to_string(b);
    std::vector<unsigned> digits(x.size() + y.size(), 0);
    for (size_t i = 0; i < x.size(); ++i) {
        for (size_t j = 0; j < y.size(); ++j) {
            digits[i + j] += unsigned(x[x.size() - 1 - i] - '0') *
                             unsigned(y[y.size() - 1 - j] - '0');
        }
    }
    unsigned carry = 0;
    for (auto& d : digits) {
        unsigned z = d + carry;
        d = z % 10;
        carry = z / 10;
    }
    if (carry != 0) throw std::logic_error("Unexpected decimal multiplication carry");
    while (digits.size() > 1 && digits.back() == 0) digits.pop_back();
    std::string output;
    output.reserve(digits.size());
    for (auto it = digits.rbegin(); it != digits.rend(); ++it) {
        output += char('0' + *it);
    }
    return output;
}

bool binary_decimal_digits(uint64_t x) noexcept {
    while (x) {
        if (x % 10 > 1) return false;
        x /= 10;
    }
    return true;
}

bool product_has_only_01(uint64_t a, uint64_t b) {
#if defined(__SIZEOF_INT128__)
    unsigned __int128 product = static_cast<unsigned __int128>(a) * b;
    while (product) {
        if (product % 10 > 1) return false;
        product /= 10;
    }
    return true;
#elif defined(_MSC_VER) && defined(_M_X64)
    unsigned __int64 hi = 0;
    const unsigned __int64 lo = _umul128(a, b, &hi);
    if (hi == 0) return binary_decimal_digits(lo);
    const std::string exact = decimal_product(a, b);
    return std::all_of(exact.begin(), exact.end(), [](char c) { return c == '0' || c == '1'; });
#else
    const std::string exact = decimal_product(a, b);
    return std::all_of(exact.begin(), exact.end(), [](char c) { return c == '0' || c == '1'; });
#endif
}

std::vector<uint8_t> make_tail_table() {
    std::vector<uint8_t> valid(TAIL_BASE, 0);
    for (unsigned flags = 0; flags < 64; ++flags) {
        uint32_t tail = 0;
        uint32_t power = 1;
        for (int digit = 0; digit < 6; ++digit) {
            if (flags & (1U << digit)) tail += power;
            power *= 10;
        }
        valid[tail] = 1;
    }
    return valid;
}

struct Config {
    uint64_t number = 0;
    uint64_t start = 2;
    uint64_t batch = 96000000;
    uint64_t stop = std::numeric_limits<uint64_t>::max();
    unsigned threads = 1;
    uint64_t report_ms = 1200;
};

Config arguments(int argc, char** argv) {
    Config cfg;
    bool has_number = false;
    for (int i = 1; i < argc; ++i) {
        if (i + 1 >= argc) throw std::invalid_argument("Missing argument value");
        const std::string arg(argv[i]);
        const uint64_t value = parse_u64(argv[++i], arg.c_str());
        if (arg == "--number") { cfg.number = value; has_number = true; }
        else if (arg == "--start") cfg.start = value;
        else if (arg == "--batch") cfg.batch = value;
        else if (arg == "--stop") cfg.stop = value;
        else if (arg == "--threads") {
            if (value > 1024) throw std::invalid_argument("Too many threads");
            cfg.threads = static_cast<unsigned>(value);
        }
        else if (arg == "--report-ms") cfg.report_ms = value;
        else throw std::invalid_argument("Unknown flag: " + arg);
    }
    if (!has_number || cfg.number == 0) throw std::invalid_argument("Number must be positive");
    if (cfg.start < 2 || cfg.stop < cfg.start) throw std::invalid_argument("Invalid multiplier interval");
    if (cfg.threads == 0 || cfg.batch == 0 || cfg.report_ms == 0) {
        throw std::invalid_argument("Threads, batch, and report-ms must be positive");
    }
    return cfg;
}

struct ScanResult {
    bool found;
    uint64_t multiplier;
};

ScanResult scan_batch(uint64_t number, uint64_t start, uint64_t count,
                      unsigned requested_threads, const std::vector<uint8_t>& table) {
    // Stripping trailing decimal zeroes is exactly equivalent for the predicate.
    uint64_t core = number;
    while (core % 10 == 0) core /= 10;
    const uint32_t n6 = static_cast<uint32_t>(core % TAIL_BASE);
    const uint64_t n9 = core % TAIL9_BASE;
    const unsigned workers = static_cast<unsigned>(std::min<uint64_t>(requested_threads, count));
    std::atomic<uint64_t> best(std::numeric_limits<uint64_t>::max());
    std::atomic<bool> found(false);
    std::vector<std::thread> threads;
    threads.reserve(workers);
    uint64_t offset = 0;
    const uint64_t per_worker = count / workers;
    const uint64_t extra = count % workers;
    for (unsigned t = 0; t < workers; ++t) {
        const uint64_t local_count = per_worker + (t < extra ? 1 : 0);
        const uint64_t local_start = start + offset;
        offset += local_count;
        threads.emplace_back([&, local_start, local_count, n6, n9, core]() {
            uint64_t m = local_start;
            uint32_t tail = static_cast<uint32_t>((uint64_t(n6) * (m % TAIL_BASE)) % TAIL_BASE);
            for (uint64_t k = 0; k < local_count; ++k) {
                if (found.load(std::memory_order_relaxed) &&
                    m >= best.load(std::memory_order_relaxed)) break;
                if (table[tail]) {
                    const uint64_t tail9 = n9 * (m % TAIL9_BASE) % TAIL9_BASE;
                    if (binary_decimal_digits(tail9) && product_has_only_01(core, m)) {
                        uint64_t seen = best.load(std::memory_order_relaxed);
                        while (m < seen && !best.compare_exchange_weak(
                               seen, m, std::memory_order_relaxed)) {}
                        found.store(true, std::memory_order_relaxed);
                        break;  // Ordered within this worker's interval.
                    }
                }
                if (k + 1 == local_count) break;  // Avoid UINT64_MAX rollover.
                ++m;
                tail += n6;
                if (tail >= TAIL_BASE) tail -= TAIL_BASE;
            }
        });
    }
    for (auto& worker : threads) worker.join();
    return { found.load(), best.load() };
}

}  // namespace

int main(int argc, char** argv) {
    try {
        const Config cfg = arguments(argc, argv);
        const auto lookup = make_tail_table();
        const auto begin = Clock::now();
        auto previous_report = begin;
        uint64_t cursor = cfg.start;
        for (;;) {
            const uint64_t remaining = cfg.stop - cursor + 1;  // Valid: cursor >= 2.
            const uint64_t count = std::min(cfg.batch, remaining);
            const ScanResult found = scan_batch(cfg.number, cursor, count, cfg.threads, lookup);
            if (found.found) {
                // If a worker found an answer, all smaller multipliers in this batch
                // were processed or excluded by exact necessary conditions.
                const std::string product = decimal_product(cfg.number, found.multiplier);
                const double elapsed = std::chrono::duration<double>(Clock::now() - begin).count();
                std::cout << "{\"event\":\"found\",\"multiplier\":\""
                          << found.multiplier << "\",\"product\":\"" << product
                          << "\",\"elapsed_s\":" << elapsed << "}" << std::endl;
                return 0;
            }
            const uint64_t last = cursor + count - 1;
            const auto now = Clock::now();
            if (std::chrono::duration_cast<std::chrono::milliseconds>(now - previous_report).count() >=
                    static_cast<long long>(std::min<uint64_t>(cfg.report_ms, 1000000000ULL)) ||
                last == cfg.stop) {
                const double elapsed = std::chrono::duration<double>(now - begin).count();
                std::cout << "{\"event\":\"progress\",\"last_completed\":\""
                          << last << "\",\"elapsed_s\":" << elapsed << "}" << std::endl;
                previous_report = now;
            }
            if (last == cfg.stop) {
                std::cout << "{\"event\":\"limit\",\"last_completed\":\""
                          << last << "\"}" << std::endl;
                return 0;
            }
            cursor = last + 1;
        }
    } catch (const std::exception& exc) {
        std::cerr << "ZeroOne native error: " << exc.what() << std::endl;
        return 2;
    }
}
