! Host-owned compatibility modules for the exact ShengBTE conductivity surface.
!
! The participant edits only Src/conductivity.f90.  These declarations expose
! the subset of the upstream config/data ABI used by that file; they are not a
! replacement for the full ShengBTE runtime.
module data
  use iso_fortran_env, only : dp => real64
  implicit none
  real(kind=dp), parameter :: kb = 1.380648813e-23_dp
  real(kind=dp), parameter :: hbar = 1.05457172647e-22_dp
end module data

module config
  use data, only : dp
  implicit none
  integer :: nbands = 0
  integer :: nptk = 0
  integer :: nticks = 0
  real(kind=dp) :: T = 0.0_dp
  real(kind=dp) :: V = 0.0_dp
end module config

function dnrm2(n, x, incx) result(value)
  use data, only : dp
  implicit none
  integer, intent(in) :: n, incx
  real(kind=dp), intent(in) :: x(*)
  real(kind=dp) :: value
  integer :: i, position

  value = 0.0_dp
  position = 1
  do i = 1, n
    value = value + x(position) * x(position)
    position = position + incx
  end do
  value = sqrt(value)
end function dnrm2
