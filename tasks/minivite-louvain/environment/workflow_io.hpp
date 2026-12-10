// Complete distributed partition history for the miniVite application workflow.
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstdlib>

inline void workflow_partition(const Graph &graph,
        const std::vector<GraphElem> &current,
        const std::vector<GraphElem> &target, int iteration) {
    const char *path = std::getenv("MINIVITE_APPLICATION_OUTPUT");
    if (!path) return;
    int rank, ranks;
    MPI_Comm_rank(graph.get_comm(), &rank);
    MPI_Comm_size(graph.get_comm(), &ranks);
    const GraphElem n = graph.get_nv();
    std::vector<int> counts(ranks), offsets(ranks);
    for (int i = 0; i < ranks; ++i) {
        counts[i] = static_cast<int>(graph.get_range(i));
        offsets[i] = static_cast<int>(graph.get_base(i));
    }
    std::vector<GraphElem> whole_current(rank == 0 ? n : 0);
    std::vector<GraphElem> whole_target(rank == 0 ? n : 0);
    MPI_Gatherv(current.data(), current.size(), MPI_GRAPH_TYPE,
        whole_current.data(), counts.data(), offsets.data(), MPI_GRAPH_TYPE,
        0, graph.get_comm());
    MPI_Gatherv(target.data(), target.size(), MPI_GRAPH_TYPE,
        whole_target.data(), counts.data(), offsets.data(), MPI_GRAPH_TYPE,
        0, graph.get_comm());
    if (rank == 0) {
        FILE *file = std::fopen(path, iteration == 1 ? "wb" : "ab");
        if (!file) MPI_Abort(graph.get_comm(), 71);
        if (iteration == 1) {
            const char magic[8] = {'M','V','P','A','R','T','0','1'};
            uint64_t order = static_cast<uint64_t>(n);
            if (std::fwrite(magic, 1, 8, file) != 8 ||
                std::fwrite(&order, 8, 1, file) != 1)
                MPI_Abort(graph.get_comm(), 72);
        }
        uint64_t step = static_cast<uint64_t>(iteration);
        if (std::fwrite(&step, 8, 1, file) != 1)
            MPI_Abort(graph.get_comm(), 72);
        for (const auto *partition : {&whole_current, &whole_target}) {
            for (GraphElem value : *partition) {
                int64_t vertex = static_cast<int64_t>(value);
                if (std::fwrite(&vertex, 8, 1, file) != 1)
                    MPI_Abort(graph.get_comm(), 72);
            }
        }
        if (std::fclose(file)) MPI_Abort(graph.get_comm(), 72);
    }
}
