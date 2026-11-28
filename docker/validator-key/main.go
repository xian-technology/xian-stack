// xian-validator-key converts a raw 32-byte seed on stdin to CometBFT's
// ML-DSA-65 FilePV key JSON on stdout. Both streams contain private material.
package main

import (
	"errors"
	"fmt"
	"io"
	"os"

	"github.com/cometbft/cometbft/crypto/mldsa65"
	cmtjson "github.com/cometbft/cometbft/libs/json"
	"github.com/cometbft/cometbft/privval"
)

func expand(in io.Reader, out io.Writer) error {
	seed, err := io.ReadAll(io.LimitReader(in, mldsa65.SeedSize+1))
	if err != nil {
		return err
	}
	if len(seed) != mldsa65.SeedSize {
		return errors.New("expected a raw 32-byte ML-DSA-65 seed on stdin")
	}
	private, err := mldsa65.GenPrivKeyFromSeed(seed)
	if err != nil {
		return err
	}
	public := private.PubKey()
	encoded, err := cmtjson.Marshal(privval.FilePVKey{Address: public.Address(), PubKey: public, PrivKey: private})
	if err != nil {
		return err
	}
	_, err = out.Write(encoded)
	return err
}

func main() {
	if err := expand(os.Stdin, os.Stdout); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
