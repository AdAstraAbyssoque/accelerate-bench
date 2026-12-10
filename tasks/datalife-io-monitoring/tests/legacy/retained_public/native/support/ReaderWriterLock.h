#ifndef ACCELBENCH_DATALIFE_READER_WRITER_LOCK_H
#define ACCELBENCH_DATALIFE_READER_WRITER_LOCK_H

// Trusted compatibility shim for the lock interface used by the pinned
// DataLife Histogram.h. The benchmark is single-threaded, but preserving the
// interface keeps the participant surface byte-identical to upstream.
#include <shared_mutex>

class ReaderWriterLock {
  public:
    unsigned int readerLock() {
        mutex_.lock_shared();
        return 0;
    }
    unsigned int readerUnlock() {
        mutex_.unlock_shared();
        return 0;
    }
    void writerLock() { mutex_.lock(); }
    void fairWriterLock() { mutex_.lock(); }
    void writerUnlock() { mutex_.unlock(); }
    void fairWriterUnlock() { mutex_.unlock(); }
    bool tryWriterLock() { return mutex_.try_lock(); }
    bool cowardlyTryWriterLock() { return mutex_.try_lock(); }
    bool tryReaderLock() { return mutex_.try_lock_shared(); }
    bool cowardlyUpdgradeWriterLock() { return mutex_.try_lock(); }
    void print() {}

  protected:
    std::shared_mutex mutex_;
};

#endif
