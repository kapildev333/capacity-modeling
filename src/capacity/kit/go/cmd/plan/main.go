package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"

	"capacity.local/client"
)

func run(ctx context.Context, in io.Reader, out io.Writer) error {
	c, err := client.New(os.Getenv("CAPACITY_URL"), os.Getenv("CAPACITY_API_KEY"))
	if err != nil {
		return err
	}
	defer c.CloseIdleConnections()
	data, err := io.ReadAll(io.LimitReader(in, client.MaxScenarioBytes+1))
	if err != nil {
		return errors.New("cannot read scenario")
	}
	result, err := c.Plan(ctx, data)
	if err != nil {
		return err
	}
	if _, err = out.Write(result.Raw); err != nil {
		return errors.New("cannot write plan")
	}
	return nil
}

func main() {
	if err := run(context.Background(), os.Stdin, os.Stdout); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
