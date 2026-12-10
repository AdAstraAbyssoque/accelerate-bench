! Host-owned minimal interfaces for exercising the locked MPAS tracer kernel.
! These modules provide only the data-pool calls used by
! mpas_tracer_advection_std.F; they are not participant editable.

module mpas_kind_types
   implicit none
   integer, parameter :: RKIND = selected_real_kind(12, 300)
end module mpas_kind_types

module mpas_derived_types
   use mpas_kind_types
   implicit none

   type mpas_pool_type
      integer, pointer :: nCells => null()
      integer, pointer :: nCellsSolve => null()
      integer, pointer :: nEdges => null()
      integer, pointer :: maxEdges => null()
      integer, dimension(:), pointer :: nEdgesOnCell => null()
      integer, dimension(:,:), pointer :: cellsOnEdge => null()
      integer, dimension(:,:), pointer :: edgesOnCell => null()
      integer, dimension(:,:), pointer :: cellsOnCell => null()
      real(kind=RKIND), dimension(:), pointer :: dvEdge => null()
      real(kind=RKIND), dimension(:), pointer :: areaCell => null()
   end type mpas_pool_type
end module mpas_derived_types

module mpas_pool_routines
   use mpas_kind_types
   use mpas_derived_types
   implicit none

   interface mpas_pool_get_dimension
      module procedure get_dimension
   end interface

   interface mpas_pool_get_array
      module procedure get_integer_array_1d
      module procedure get_integer_array_2d
      module procedure get_real_array_1d
   end interface

contains

   subroutine get_dimension(pool, name, value)
      type(mpas_pool_type), intent(in) :: pool
      character(len=*), intent(in) :: name
      integer, pointer, intent(out) :: value

      select case (trim(name))
      case ('nCells')
         value => pool%nCells
      case ('nCellsSolve')
         value => pool%nCellsSolve
      case ('nEdges')
         value => pool%nEdges
      case ('maxEdges')
         value => pool%maxEdges
      case default
         error stop 91
      end select
   end subroutine get_dimension

   subroutine get_integer_array_1d(pool, name, value)
      type(mpas_pool_type), intent(in) :: pool
      character(len=*), intent(in) :: name
      integer, dimension(:), pointer, intent(out) :: value

      select case (trim(name))
      case ('nEdgesOnCell')
         value => pool%nEdgesOnCell
      case default
         error stop 92
      end select
   end subroutine get_integer_array_1d

   subroutine get_integer_array_2d(pool, name, value)
      type(mpas_pool_type), intent(in) :: pool
      character(len=*), intent(in) :: name
      integer, dimension(:,:), pointer, intent(out) :: value

      select case (trim(name))
      case ('cellsOnEdge')
         value => pool%cellsOnEdge
      case ('edgesOnCell')
         value => pool%edgesOnCell
      case ('cellsOnCell')
         value => pool%cellsOnCell
      case default
         error stop 93
      end select
   end subroutine get_integer_array_2d

   subroutine get_real_array_1d(pool, name, value)
      type(mpas_pool_type), intent(in) :: pool
      character(len=*), intent(in) :: name
      real(kind=RKIND), dimension(:), pointer, intent(out) :: value

      select case (trim(name))
      case ('dvEdge')
         value => pool%dvEdge
      case ('areaCell')
         value => pool%areaCell
      case default
         error stop 94
      end select
   end subroutine get_real_array_1d
end module mpas_pool_routines

module mpas_log
   implicit none
   integer, parameter :: MPAS_LOG_WARN = 1
contains
   subroutine mpas_log_write(message, level)
      character(len=*), intent(in) :: message
      integer, intent(in) :: level
      if (level < 0 .and. len_trim(message) < 0) error stop 95
   end subroutine mpas_log_write
end module mpas_log

module mpas_tracer_advection_helpers
   use mpas_kind_types
   implicit none
contains
   real(kind=RKIND) function mpas_tracer_advection_vflux4(q_im2, q_im1, q_i, q_ip1, w)
      real(kind=RKIND), intent(in) :: q_im2, q_im1, q_i, q_ip1, w
      mpas_tracer_advection_vflux4 = &
         w * (7.0_RKIND * (q_i + q_im1) - (q_ip1 + q_im2)) / 12.0_RKIND
   end function mpas_tracer_advection_vflux4

   real(kind=RKIND) function mpas_tracer_advection_vflux3(q_im2, q_im1, q_i, q_ip1, w, coef)
      real(kind=RKIND), intent(in) :: q_im2, q_im1, q_i, q_ip1, w, coef
      mpas_tracer_advection_vflux3 = &
         (w * (7.0_RKIND * (q_i + q_im1) - (q_ip1 + q_im2)) &
         - coef * abs(w) * ((q_ip1 - q_im2) - 3.0_RKIND * (q_i - q_im1))) &
         / 12.0_RKIND
   end function mpas_tracer_advection_vflux3
end module mpas_tracer_advection_helpers
