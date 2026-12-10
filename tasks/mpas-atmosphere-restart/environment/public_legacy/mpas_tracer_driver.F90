program mpas_tracer_driver
   use mpas_kind_types
   use mpas_derived_types
   use mpas_tracer_advection_std
   implicit none

   integer, target :: nCells, nCellsSolve, nEdges, maxEdges
   integer :: nVert, nTracers, repetitions, horizOrder, vertOrder, seed
   integer :: explicitOptions, err, iCell, iEdge, i, k, iTracer, rep
   integer :: cell1, cell2, previousCell, nextCell
   integer, dimension(:), pointer :: nEdgesOnCell, maxLevelCell, maxLevelEdgeTop
   integer, dimension(:), pointer :: nAdvCellsForEdge
   integer, dimension(:,:), pointer :: cellsOnEdge, edgesOnCell, cellsOnCell
   integer, dimension(:,:), pointer :: advCellsForEdge, highOrderAdvectionMask
   integer, dimension(:,:), pointer :: edgeSignOnCell
   real(kind=RKIND), dimension(:), pointer :: dvEdge, areaCell, verticalDivergenceFactor
   real(kind=RKIND), dimension(:,:), allocatable :: advCoefs, advCoefs3
   real(kind=RKIND), dimension(:,:), allocatable :: normalFlux, normalFluxBase
   real(kind=RKIND), dimension(:,:), allocatable :: w, wBase
   real(kind=RKIND), dimension(:,:), allocatable :: layerThickness, verticalCellSize
   real(kind=RKIND), dimension(:,:), allocatable :: tendLayerThickness
   real(kind=RKIND), dimension(:,:,:), allocatable :: tracers, tend
   real(kind=RKIND) :: factor, aggregateChecksum, aggregateSquares, finalSum, weight
   type(mpas_pool_type) :: meshPool

   call read_integer_argument(1, nCells)
   call read_integer_argument(2, nVert)
   call read_integer_argument(3, nTracers)
   call read_integer_argument(4, repetitions)
   call read_integer_argument(5, horizOrder)
   call read_integer_argument(6, vertOrder)
   call read_integer_argument(7, seed)
   call read_integer_argument(8, explicitOptions)
   if (nCells < 4 .or. nCells > 4096) error stop 10
   if (nVert < 4 .or. nVert > 64) error stop 11
   if (nTracers < 1 .or. nTracers > 16) error stop 12
   if (repetitions < 1 .or. repetitions > 2000000) error stop 13
   if (.not. (horizOrder == 2 .or. horizOrder == 3 .or. horizOrder == 4)) error stop 14
   if (.not. (vertOrder == 2 .or. vertOrder == 3 .or. vertOrder == 4)) error stop 15
   if (.not. (explicitOptions == 0 .or. explicitOptions == 1)) error stop 16

   nCellsSolve = nCells
   nEdges = nCells
   maxEdges = 2

   allocate(nEdgesOnCell(nCells + 1), maxLevelCell(nCells + 1))
   allocate(maxLevelEdgeTop(nEdges + 1), nAdvCellsForEdge(nEdges))
   allocate(cellsOnEdge(2, nEdges), edgesOnCell(maxEdges, nCells + 1))
   allocate(cellsOnCell(maxEdges, nCells + 1), advCellsForEdge(4, nEdges))
   allocate(highOrderAdvectionMask(nVert, nEdges + 1))
   allocate(edgeSignOnCell(maxEdges, nCells + 1))
   allocate(dvEdge(nEdges), areaCell(nCells + 1), verticalDivergenceFactor(nVert))
   allocate(advCoefs(4, nEdges), advCoefs3(4, nEdges))
   allocate(normalFlux(nVert, nEdges), normalFluxBase(nVert, nEdges))
   allocate(w(nVert + 1, nCells), wBase(nVert + 1, nCells))
   allocate(layerThickness(nVert, nCells), verticalCellSize(nVert, nCells))
   allocate(tendLayerThickness(nVert, nCells))
   allocate(tracers(nTracers, nVert, nCells + 1), tend(nTracers, nVert, nCells + 1))

   nEdgesOnCell = 0
   maxLevelCell = nVert
   maxLevelEdgeTop = nVert
   edgesOnCell = 0
   cellsOnCell = 0
   edgeSignOnCell = 0
   highOrderAdvectionMask = merge(0, 1, horizOrder == 2)
   verticalDivergenceFactor = 1.0_RKIND
   advCoefs = 0.0_RKIND
   advCoefs3 = 0.0_RKIND
   nAdvCellsForEdge = merge(0, 4, horizOrder == 2)

   do iEdge = 1, nEdges
      cell1 = iEdge
      cell2 = modulo(iEdge, nCells) + 1
      previousCell = modulo(iEdge - 2, nCells) + 1
      nextCell = modulo(iEdge + 1, nCells) + 1
      cellsOnEdge(:, iEdge) = [cell1, cell2]
      advCellsForEdge(:, iEdge) = [cell1, cell2, previousCell, nextCell]
      dvEdge(iEdge) = 1.0_RKIND + 0.015_RKIND * real(modulo(iEdge + seed, 7), RKIND)
      advCoefs(:, iEdge) = dvEdge(iEdge) * [0.31_RKIND, 0.29_RKIND, 0.21_RKIND, 0.19_RKIND]
      advCoefs3(:, iEdge) = dvEdge(iEdge) * [0.11_RKIND, -0.09_RKIND, 0.07_RKIND, -0.05_RKIND]
   end do

   do iCell = 1, nCells
      nEdgesOnCell(iCell) = 2
      edgesOnCell(1, iCell) = iCell
      edgesOnCell(2, iCell) = modulo(iCell - 2, nCells) + 1
      cellsOnCell(1, iCell) = modulo(iCell, nCells) + 1
      cellsOnCell(2, iCell) = modulo(iCell - 2, nCells) + 1
      edgeSignOnCell(1, iCell) = -1
      edgeSignOnCell(2, iCell) = 1
      areaCell(iCell) = 1.0_RKIND + 0.025_RKIND * real(modulo(iCell + seed, 9), RKIND)
      do k = 1, nVert
         layerThickness(k, iCell) = 1.0_RKIND + 0.01_RKIND * real(k, RKIND)
         verticalCellSize(k, iCell) = 0.8_RKIND + 0.02_RKIND * real(modulo(k + iCell, 11), RKIND)
      end do
   end do
   areaCell(nCells + 1) = areaCell(1)
   tendLayerThickness = 0.0_RKIND

   do iTracer = 1, nTracers
      do k = 1, nVert
         do iCell = 1, nCells
            tracers(iTracer, k, iCell) = 0.55_RKIND + 0.23_RKIND * sin(&
               0.017_RKIND * real(seed + 13 * iTracer + 17 * k + 19 * iCell, RKIND))
         end do
         tracers(iTracer, k, nCells + 1) = tracers(iTracer, k, 1)
      end do
   end do

   do k = 1, nVert
      do iEdge = 1, nEdges
         normalFluxBase(k, iEdge) = 0.035_RKIND * cos(&
            0.013_RKIND * real(seed + 11 * k + 7 * iEdge, RKIND))
      end do
   end do
   wBase = 0.0_RKIND
   do k = 2, nVert
      do iCell = 1, nCells
         wBase(k, iCell) = 0.018_RKIND * sin(&
            0.019_RKIND * real(seed + 5 * k + 3 * iCell, RKIND))
      end do
   end do

   meshPool%nCells => nCells
   meshPool%nCellsSolve => nCellsSolve
   meshPool%nEdges => nEdges
   meshPool%maxEdges => maxEdges
   meshPool%nEdgesOnCell => nEdgesOnCell
   meshPool%cellsOnEdge => cellsOnEdge
   meshPool%edgesOnCell => edgesOnCell
   meshPool%cellsOnCell => cellsOnCell
   meshPool%dvEdge => dvEdge
   meshPool%areaCell => areaCell

   err = 0
   call mpas_tracer_advection_std_init(horizOrder, vertOrder, 0.25_RKIND, .true., .false., err)
   if (err /= 0) error stop 17

   aggregateChecksum = 0.0_RKIND
   aggregateSquares = 0.0_RKIND
   finalSum = 0.0_RKIND
   do rep = 1, repetitions
      factor = 1.0_RKIND + 1.0e-6_RKIND * real(modulo(rep + seed, 17), RKIND)
      normalFlux = normalFluxBase * factor
      w = wBase * factor
      tend = 0.0_RKIND
      if (explicitOptions == 1) then
         call mpas_tracer_advection_std_tend(&
            tracers, advCoefs, advCoefs3, nAdvCellsForEdge, advCellsForEdge, normalFlux, &
            w, layerThickness, verticalCellSize, 1.0_RKIND, meshPool, tendLayerThickness, tend, &
            maxLevelCell, maxLevelEdgeTop, highOrderAdvectionMask, verticalDivergenceFactor, edgeSignOnCell)
      else
         call mpas_tracer_advection_std_tend(&
            tracers, advCoefs, advCoefs3, nAdvCellsForEdge, advCellsForEdge, normalFlux, &
            w, layerThickness, verticalCellSize, 1.0_RKIND, meshPool, tendLayerThickness, tend)
      end if
      finalSum = 0.0_RKIND
      do iCell = 1, nCells
         do k = 1, nVert
            do iTracer = 1, nTracers
               weight = real(1 + modulo(3 * iTracer + 5 * k + 7 * iCell, 17), RKIND) / 17.0_RKIND
               aggregateChecksum = aggregateChecksum + tend(iTracer, k, iCell) * weight
               aggregateSquares = aggregateSquares + tend(iTracer, k, iCell) ** 2
               finalSum = finalSum + tend(iTracer, k, iCell)
            end do
         end do
      end do
   end do

   write(*, '(ES25.16E3,1X,ES25.16E3,1X,ES25.16E3)') &
      aggregateChecksum, aggregateSquares, finalSum

contains

   subroutine read_integer_argument(position, value)
      integer, intent(in) :: position
      integer, intent(out) :: value
      character(len=64) :: text
      integer :: status

      call get_command_argument(position, text, status=status)
      if (status /= 0 .or. len_trim(text) == 0) error stop 20
      read(text, *, iostat=status) value
      if (status /= 0) error stop 21
   end subroutine read_integer_argument
end program mpas_tracer_driver
