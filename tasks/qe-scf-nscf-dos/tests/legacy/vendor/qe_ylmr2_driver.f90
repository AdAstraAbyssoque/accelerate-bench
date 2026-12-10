program qe_ylmr2_driver
  use, intrinsic :: iso_fortran_env, only: int64, real64
  use upf_kinds, only: DP
  use upf_const, only: pi, fpi
  implicit none

  integer :: family, lmax, lmax2, ng, repetitions, repetition, index
  integer(int64) :: seed
  real(DP), allocatable :: g(:, :), gg(:), ylm(:, :)

  call parse_arguments(family, lmax, ng, repetitions, seed)
  lmax2 = (lmax + 1) ** 2
  allocate(g(3, ng), gg(ng), ylm(ng, lmax2))
  call build_vectors(family, seed, g, gg)
  do repetition = 1, repetitions
#ifdef USE_QE_REFERENCE
     call reference_ylmr2(lmax, ng, g, gg, ylm)
#else
     call ylmr2(lmax2, ng, g, gg, ylm)
#endif
     call update_vectors(g, gg, ylm, lmax2, repetition)
  end do
  call print_aggregates(ylm)

contains

  subroutine parse_arguments(family_out, lmax_out, ng_out, repetitions_out, seed_out)
    integer, intent(out) :: family_out, lmax_out, ng_out, repetitions_out
    integer(int64), intent(out) :: seed_out
    character(len=64) :: argument
    integer :: status
    if (command_argument_count() /= 5) then
       write(0, '(A)') 'usage: qe_ylmr2_driver family lmax ng repetitions seed'
       error stop 2
    end if
    call get_command_argument(1, argument); read(argument, *, iostat=status) family_out
    if (status /= 0) error stop 2
    call get_command_argument(2, argument); read(argument, *, iostat=status) lmax_out
    if (status /= 0) error stop 2
    call get_command_argument(3, argument); read(argument, *, iostat=status) ng_out
    if (status /= 0) error stop 2
    call get_command_argument(4, argument); read(argument, *, iostat=status) repetitions_out
    if (status /= 0) error stop 2
    call get_command_argument(5, argument); read(argument, *, iostat=status) seed_out
    if (status /= 0) error stop 2
    if (family_out < 0 .or. family_out > 1 .or. lmax_out < 1 .or. lmax_out > 25 .or. &
        ng_out < 16 .or. ng_out > 1000000 .or. repetitions_out < 1 .or. &
        repetitions_out > 10000 .or. seed_out < 1_int64) error stop 2
  end subroutine parse_arguments

  subroutine build_vectors(family_in, seed_in, vectors, norms)
    integer, intent(in) :: family_in
    integer(int64), intent(in) :: seed_in
    real(DP), intent(out) :: vectors(:, :), norms(:)
    integer :: i, pattern
    real(DP) :: angle, phase, radius
    phase = real(modulo(seed_in, 1000003_int64), DP) / 1000003.0_DP
    do i = 1, size(norms)
       angle = modulo(0.7548776662466927_DP * real(i, DP) + 2.0_DP * pi * phase, 2.0_DP * pi)
       radius = 0.35_DP + modulo(real(104729 * i, DP) * 0.000001_DP + phase, 4.75_DP)
       if (family_in == 0) then
          vectors(1, i) = radius * cos(angle)
          vectors(2, i) = radius * sin(angle)
          vectors(3, i) = 0.5_DP * radius * sin(0.6180339887498948_DP * angle + phase)
       else
          pattern = modulo(i - 1, 8)
          select case (pattern)
          case (0)
             vectors(:, i) = 0.0_DP
          case (1)
             vectors(:, i) = [1.0e-12_DP, radius, 0.25_DP * radius]
          case (2)
             vectors(:, i) = [-1.0e-12_DP, -radius, -0.5_DP * radius]
          case (3)
             vectors(:, i) = [-radius, 0.4_DP * radius, 0.1_DP * radius]
          case (4)
             vectors(:, i) = [radius, -0.3_DP * radius, -0.2_DP * radius]
          case (5)
             vectors(:, i) = [0.0_DP, 0.0_DP, radius]
          case (6)
             vectors(:, i) = [0.0_DP, -radius, 0.0_DP]
          case default
             vectors(:, i) = [radius * cos(angle), radius * sin(angle), 1.0e-10_DP]
          end select
       end if
       norms(i) = sum(vectors(:, i) ** 2)
    end do
  end subroutine build_vectors

  subroutine update_vectors(vectors, norms, harmonics, harmonic_count, step)
    real(DP), intent(inout) :: vectors(:, :), norms(:)
    real(DP), intent(in) :: harmonics(:, :)
    integer, intent(in) :: harmonic_count, step
    integer :: i
    real(DP) :: scale
    scale = 1.0e-7_DP * real(1 + modulo(step, 7), DP)
    do i = 1, size(norms)
       vectors(1, i) = vectors(1, i) + scale * harmonics(i, min(3, harmonic_count))
       vectors(2, i) = vectors(2, i) - scale * harmonics(i, min(4, harmonic_count))
       vectors(3, i) = vectors(3, i) + scale * harmonics(i, min(2, harmonic_count))
       norms(i) = sum(vectors(:, i) ** 2)
    end do
  end subroutine update_vectors

  subroutine reference_ylmr2(maximum_l, vector_count, vectors, norms, harmonics)
    integer, intent(in) :: maximum_l, vector_count
    real(DP), intent(in) :: vectors(3, vector_count), norms(vector_count)
    real(DP), intent(out) :: harmonics(vector_count, (maximum_l + 1) ** 2)
    real(DP) :: p(0:maximum_l, 0:maximum_l)
    real(DP) :: cost, sent, phi, norm, ratio, magnitude
    integer :: i, l, m, k, cosine_index
    harmonics = 0.0_DP
    do i = 1, vector_count
       magnitude = sqrt(norms(i))
       if (magnitude < 1.0e-9_DP) then
          cost = 0.0_DP
       else
          cost = vectors(3, i) / magnitude
       end if
       sent = sqrt(max(0.0_DP, 1.0_DP - cost * cost))
       if (vectors(1, i) > 1.0e-9_DP) then
          phi = atan(vectors(2, i) / vectors(1, i))
       else if (vectors(1, i) < -1.0e-9_DP) then
          phi = atan(vectors(2, i) / vectors(1, i)) + pi
       else
          phi = sign(pi / 2.0_DP, vectors(2, i))
       end if
       p = 0.0_DP
       p(0, 0) = 1.0_DP
       do m = 1, maximum_l
          p(m, m) = -real(2 * m - 1, DP) * sent * p(m - 1, m - 1)
       end do
       do m = 0, maximum_l - 1
          p(m + 1, m) = real(2 * m + 1, DP) * cost * p(m, m)
       end do
       do m = 0, maximum_l
          do l = m + 2, maximum_l
             p(l, m) = (real(2 * l - 1, DP) * cost * p(l - 1, m) - &
                         real(l + m - 1, DP) * p(l - 2, m)) / real(l - m, DP)
          end do
       end do
       do l = 0, maximum_l
          ratio = 1.0_DP
          harmonics(i, l * l + 1) = sqrt(real(2 * l + 1, DP) / fpi) * p(l, 0)
          do m = 1, l
             ratio = 1.0_DP
             do k = l - m + 1, l + m
                ratio = ratio / real(k, DP)
             end do
             norm = sqrt(2.0_DP * real(2 * l + 1, DP) / fpi * ratio)
             cosine_index = l * l + 2 * m
             harmonics(i, cosine_index) = norm * p(l, m) * cos(real(m, DP) * phi)
             harmonics(i, cosine_index + 1) = norm * p(l, m) * sin(real(m, DP) * phi)
          end do
       end do
    end do
  end subroutine reference_ylmr2

  subroutine print_aggregates(harmonics)
    real(DP), intent(in) :: harmonics(:, :)
    real(real64) :: total, absolute_total, squared_total, weighted_total, maximum_absolute
    integer :: i, j
    total = 0.0_real64
    absolute_total = 0.0_real64
    squared_total = 0.0_real64
    weighted_total = 0.0_real64
    maximum_absolute = 0.0_real64
    do j = 1, size(harmonics, 2)
       do i = 1, size(harmonics, 1)
          if (.not. is_finite(harmonics(i, j))) error stop 3
          total = total + harmonics(i, j)
          absolute_total = absolute_total + abs(harmonics(i, j))
          squared_total = squared_total + harmonics(i, j) ** 2
          weighted_total = weighted_total + harmonics(i, j) * real(1 + modulo(i + 17 * j, 1021), real64)
          maximum_absolute = max(maximum_absolute, abs(harmonics(i, j)))
       end do
    end do
    write(*, '(I0,1X,ES26.17E3,1X,ES26.17E3,1X,ES26.17E3,1X,ES26.17E3,1X,ES26.17E3)') &
      size(harmonics), total, absolute_total, squared_total, weighted_total, maximum_absolute
  end subroutine print_aggregates

  logical function is_finite(value)
    real(DP), intent(in) :: value
    is_finite = (value == value) .and. (abs(value) <= huge(value))
  end function is_finite

end program qe_ylmr2_driver
