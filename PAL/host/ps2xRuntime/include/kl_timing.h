#pragma once
#include <chrono>
#include <cstdio>
#include <cstdlib>
struct KlTiming {
    using Clock=std::chrono::steady_clock;
    struct Stats { Clock::time_point last=Clock::now(); double seconds=0; unsigned calls=0; };
    const char* name;
    Stats& stats;
    Clock::time_point start;
    KlTiming(const char* label,Stats& s): name(label),stats(s),start(Clock::now()) {}
    ~KlTiming(){
        auto now=Clock::now();
        stats.seconds+=std::chrono::duration<double>(now-start).count();
        ++stats.calls;
        double elapsed=std::chrono::duration<double>(now-stats.last).count();
        if(elapsed>5){
            if(std::getenv("PS2X_PERF_LOG")) std::fprintf(stderr,"[timing] %s %.1f%% %u calls\n",name,100*stats.seconds/elapsed,stats.calls);
            stats = Stats{};
        }
    }
};
