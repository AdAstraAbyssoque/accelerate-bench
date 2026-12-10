#ifndef ACCELBENCH_OPENFOAM_LDU_MATRIX_SHIM_H
#define ACCELBENCH_OPENFOAM_LDU_MATRIX_SHIM_H

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <memory>
#include <utility>
#include <vector>

namespace Foam
{

using scalar = double;
using label = int;
using direction = unsigned int;

template<class T>
class Field
{
    std::vector<T> values_;

public:
    Field() = default;
    explicit Field(label size) : values_(static_cast<std::size_t>(size)) {}
    Field(label size, const T& value) : values_(static_cast<std::size_t>(size), value) {}
    explicit Field(std::vector<T> values) : values_(std::move(values)) {}

    T* begin() { return values_.data(); }
    const T* begin() const { return values_.data(); }
    label size() const { return static_cast<label>(values_.size()); }
    T& operator[](label index) { return values_[static_cast<std::size_t>(index)]; }
    const T& operator[](label index) const { return values_[static_cast<std::size_t>(index)]; }
};

using scalarField = Field<scalar>;
using labelUList = Field<label>;
using labelList = Field<label>;

inline scalarField operator-(const scalarField& input)
{
    scalarField result(input.size());
    for (label index = 0; index < input.size(); ++index)
    {
        result[index] = -input[index];
    }
    return result;
}

template<template<class> class FieldType, class T>
class FieldField
{
    std::vector<FieldType<T>> values_;

public:
    FieldField() = default;
    explicit FieldField(label size) : values_(static_cast<std::size_t>(size)) {}
    label size() const { return static_cast<label>(values_.size()); }
    const FieldType<T>& operator[](label index) const { return values_[static_cast<std::size_t>(index)]; }
    FieldType<T>& operator[](label index) { return values_[static_cast<std::size_t>(index)]; }
    void set(label index, const FieldType<T>& value) { values_[static_cast<std::size_t>(index)] = value; }
};

template<class T>
class tmp
{
    mutable std::shared_ptr<T> value_;

public:
    explicit tmp(T* value) : value_(value) {}
    explicit tmp(const T& value) : value_(const_cast<T*>(&value), [](T*) {}) {}
    T& operator()() const { return *value_; }
    void clear() const {}
};

class lduInterfaceFieldPtrsList
{
public:
    label size() const { return 0; }
    bool set(label) const { return false; }
};

class lduAddressing
{
    labelUList lower_;
    labelUList upper_;
    labelUList emptyPatch_;
    label size_;

public:
    lduAddressing(label size, labelUList lower, labelUList upper)
    : lower_(std::move(lower)), upper_(std::move(upper)), size_(size) {}

    const labelUList& lowerAddr() const { return lower_; }
    const labelUList& upperAddr() const { return upper_; }
    const labelUList& patchAddr(label) const { return emptyPatch_; }
    label size() const { return size_; }
};

class lduMatrix
{
    lduAddressing addressing_;
    scalarField diag_;
    scalarField upper_;
    scalarField lower_;

public:
    lduMatrix(lduAddressing addressing, scalarField diag, scalarField upper, scalarField lower)
    : addressing_(std::move(addressing)), diag_(std::move(diag)), upper_(std::move(upper)), lower_(std::move(lower)) {}

    const lduAddressing& lduAddr() const { return addressing_; }
    const scalarField& diag() const { return diag_; }
    const scalarField& upper() const { return upper_; }
    const scalarField& lower() const { return lower_; }

    void initMatrixInterfaces
    (
        const FieldField<Field, scalar>&,
        const lduInterfaceFieldPtrsList&,
        const scalarField&,
        scalarField&,
        direction
    ) const {}

    void updateMatrixInterfaces
    (
        const FieldField<Field, scalar>&,
        const lduInterfaceFieldPtrsList&,
        const scalarField&,
        scalarField&,
        direction
    ) const {}

    void Amul(scalarField&, const tmp<scalarField>&, const FieldField<Field, scalar>&, const lduInterfaceFieldPtrsList&, direction) const;
    void Tmul(scalarField&, const tmp<scalarField>&, const FieldField<Field, scalar>&, const lduInterfaceFieldPtrsList&, direction) const;
    void sumA(scalarField&, const FieldField<Field, scalar>&, const lduInterfaceFieldPtrsList&) const;
    void residual(scalarField&, const scalarField&, const scalarField&, const FieldField<Field, scalar>&, const lduInterfaceFieldPtrsList&, direction) const;
    tmp<scalarField> residual(const scalarField&, const scalarField&, const FieldField<Field, scalar>&, const lduInterfaceFieldPtrsList&, direction) const;
};

} // namespace Foam

#define forAll(list, index) for (Foam::label index = 0; index < (list).size(); ++index)

#endif
