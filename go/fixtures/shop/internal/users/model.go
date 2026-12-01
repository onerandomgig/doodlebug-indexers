package users

import "gorm.io/gorm"

// User is a customer who can sign in.
type User struct {
	gorm.Model
	Email string `gorm:"column:email;not null"`
	Name  string
}

// Address is where a user's orders go.
type Address struct {
	ID     uint `gorm:"primaryKey"`
	UserID uint
	User   User
	Street string
}

func (Address) TableName() string { return "user_addresses" }
