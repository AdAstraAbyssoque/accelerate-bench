module upf_kinds
  implicit none
  integer, parameter :: DP = selected_real_kind(14, 200)
end module upf_kinds

module upf_const
  use upf_kinds, only: DP
  implicit none
  real(DP), parameter :: pi = acos(-1.0_DP)
  real(DP), parameter :: fpi = 4.0_DP * pi
end module upf_const

subroutine upf_error(caller, message, code)
  implicit none
  character(len=*), intent(in) :: caller, message
  integer, intent(in) :: code
  write(0, '(A,1X,A,1X,I0)') trim(caller), trim(message), code
  error stop 2
end subroutine upf_error
